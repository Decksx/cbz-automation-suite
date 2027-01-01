"""Add, remove or rename one tag in every book a tag search finds: plan, then apply.

Three steps, like :mod:`comic_automation.library.tag_bulk`:

``plan``
    Read-only. Runs the tag search against the tag index, re-checks each book
    on disk (its size and modification time must still match the index),
    reads its ComicInfo.xml and works out the field's new value. Books the
    change wouldn't alter are skipped. The plan file lists each book with its
    size, modification time and ComicInfo SHA-256, and the old and new value.
    The digest and count are printed, plus a note when the edit changes more
    than 10% of a library, because the nightly backup stops when more than 10%
    of a library's backup would go to its holding folder.

``apply``
    Carries out one plan. Refuses unless ``--expect-digest`` and
    ``--expect-count`` match the plan file. Stop the watcher and Camelia first:
    they rewrite books too. For each book: re-check its size, modification time
    and ComicInfo; write the new archive beside it as
    ``<name>.tagedit-partial``, copying every other entry unchanged and in
    order; check the new archive lists the same entries with the same sizes
    and CRC-32s; flush it; then replace the book with one rename. The original
    ComicInfo.xml goes into ``<plan>.journal.jsonl`` before the replace, so a
    crash never loses it and ``undo`` can put it back. At the end the edited
    books, and only those, are re-read into the tag index.

``undo``
    Writes each book's original ComicInfo.xml back, newest first, when the book
    still carries the one apply wrote.

Only ComicInfo.xml changes: page images are copied, never re-encoded. Originals
aren't copied anywhere else, because the nightly backup already keeps the
previous version of every changed book in its 30-day holding folder.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import time
import zipfile
import zlib
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator
from xml.etree import ElementTree
from xml.sax.saxutils import escape

from comic_automation.database import dal
from comic_automation.library import tag_index
from comic_automation.library.tag_bulk import Journal, Refused, journal_path

PLAN_CONTRACT = "tag-edit-plan-v1"
OPERATIONS = ("add", "remove", "rename")
ELEMENTS = {"tags": "Tags", "genre": "Genre"}
PARTIAL_SUFFIX = ".tagedit-partial"
BACKUP_HOLD_SHARE = 0.10
PAGE = 1000
CHUNK = 1024 * 1024
MAX_COMICINFO = 1024 * 1024
REPLACE_TRIES = 5
# What reading or copying a damaged, encrypted or unusual archive can raise.
ARCHIVE_ERRORS = (OSError, EOFError, zipfile.BadZipFile, zipfile.LargeZipFile,
                  NotImplementedError, RuntimeError, zlib.error)
XML_ERRORS = (ValueError, ElementTree.ParseError)

_DECLARED_ENCODING = re.compile(rb"""^\s*<\?xml[^>]*?encoding\s*=\s*["']([^"']+)["']""", re.I)


# ----------------------------------------------------------------- helpers
def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def clean_tag(tag: str) -> str:
    """A tag as it will be written: inner whitespace collapsed, no separators."""
    cleaned = " ".join((tag or "").split())
    if not cleaned:
        raise ValueError("a tag can't be empty")
    if re.search(r"[,;]", cleaned):
        raise ValueError(f"a tag can't contain a comma or semicolon: {tag!r}")
    return cleaned


def edited_value(current: str | None, operation: str, tag: str, new_tag: str | None = None) -> str | None:
    """The field's new text after one add, remove or rename; None if unchanged.

    Matching is case-insensitive and whitespace-normalised, as in the tag
    index. A rename onto a tag the book already has leaves one copy.
    """
    tags = tag_index.split_tags(current)
    keys = [tag_index.tag_key(t) for t in tags]
    key = tag_index.tag_key(tag)
    if operation == "add":
        if key in keys:
            return None
        result = [*tags, clean_tag(tag)]
    elif operation == "remove":
        if key not in keys:
            return None
        result = [t for t, k in zip(tags, keys) if k != key]
    elif operation == "rename":
        if key not in keys:
            return None
        replacement = clean_tag(new_tag or "")
        result, seen = [], set()
        for t, k in zip(tags, keys):
            if k == key:
                t, k = replacement, tag_index.tag_key(replacement)
            if k not in seen:
                seen.add(k)
                result.append(t)
        if result == tags:
            return None
    else:
        raise ValueError(f"operation must be one of {OPERATIONS}")
    return ", ".join(result)


def _comicinfo_entry(archive: zipfile.ZipFile) -> zipfile.ZipInfo:
    """The one ComicInfo.xml entry, found the way the tag index finds it."""
    found = [info for info in archive.infolist() if Path(info.filename).name.casefold() == "comicinfo.xml"]
    if not found:
        raise ValueError("the book has no ComicInfo.xml")
    if len(found) > 1:
        raise ValueError("the book has more than one ComicInfo.xml")
    if found[0].file_size > MAX_COMICINFO:
        raise ValueError("ComicInfo.xml is over 1 MiB")
    return found[0]


def _decode(payload: bytes) -> tuple[str, bytes]:
    bom = b"\xef\xbb\xbf" if payload.startswith(b"\xef\xbb\xbf") else b""
    declared = _DECLARED_ENCODING.match(payload[len(bom):])
    if declared and declared.group(1).decode("ascii", "replace").lower() not in ("utf-8", "utf8"):
        raise ValueError(f"ComicInfo.xml is declared {declared.group(1).decode('ascii', 'replace')}, not UTF-8")
    lowered = payload.lower()
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        raise ValueError("ComicInfo.xml has a DTD or entity")
    return payload[len(bom):].decode("utf-8"), bom


def _signature(element: ElementTree.Element) -> tuple:
    """An element's whole subtree, ignoring whitespace around it."""
    return (element.tag, dict(element.attrib), (element.text or "").strip(),
            [(_signature(child), (child.tail or "").strip()) for child in element])


def _others(root: ElementTree.Element, skip: str) -> list[tuple]:
    return [(_signature(child), (child.tail or "").strip()) for child in root if child.tag != skip]


def field_value(payload: bytes, field: str) -> str | None:
    """The text of one ComicInfo field, or None if the element is absent."""
    text, _ = _decode(payload)
    element = ElementTree.fromstring(text).find(ELEMENTS[field])
    return None if element is None else (element.text or "")


def rewrite_comicinfo(payload: bytes, field: str, value: str) -> bytes:
    """``payload`` with one field's text set to ``value``; '' removes the element.

    Only that element's bytes change: the rest of the document, including the
    declaration, namespaces, spacing and a UTF-8 byte-order mark, is kept as it
    was. The result is parsed back and refused unless the field reads
    ``value`` and every other element is unchanged.
    """
    element = ELEMENTS[field]
    text, bom = _decode(payload)
    before = ElementTree.fromstring(text)
    current = before.find(element)
    if current is not None and len(current):
        raise ValueError(f"<{element}> holds child elements, not a plain list")
    # Self-closing first, so "<Tags />" never runs on to a later "</Tags>".
    pattern = re.compile(rf"<{element}(?:\s[^>]*)?/>|<{element}(?:\s[^>]*)?(?<!/)>.*?</{element}\s*>", re.S)
    # With no top-level element, any match is nested (some downloaders keep
    # their own <Extra><Tags>), so a new top-level one is added instead.
    found = list(pattern.finditer(text)) if current is not None else []
    if len(found) > 1:
        raise ValueError(f"ComicInfo.xml has more than one <{element}>")
    new_element = f"<{element}>{escape(value)}</{element}>"
    if found:
        start, end = found[0].span()
        if value:
            text = text[:start] + new_element + text[end:]
        else:
            line_start = text.rfind("\n", 0, start) + 1
            line_end = text.find("\n", end)
            if not text[line_start:start].strip() and (line_end == -1 or not text[end:line_end].strip()):
                start, end = line_start, (line_end + 1 if line_end != -1 else end)
            text = text[:start] + text[end:]
    elif value:
        close = text.rfind("</ComicInfo>")
        if close == -1:
            raise ValueError("ComicInfo.xml has no </ComicInfo>")
        line_start = text.rfind("\n", 0, close) + 1
        if text[line_start:close].strip():
            text = text[:close] + new_element + text[close:]
        else:
            indent = re.search(r"\n([ \t]+)<", text)
            newline = "\r\n" if "\r\n" in text else "\n"
            child = (indent.group(1) if indent else "  ") + new_element + newline
            text = text[:line_start] + child + text[line_start:]
    after = ElementTree.fromstring(text)
    got = after.find(element)
    got_text = "" if got is None else (got.text or "")
    if got_text != value or (got is None) != (not value):
        raise ValueError(f"the edited <{element}> doesn't read back as planned")
    if _others(after, element) != _others(before, element) or after.attrib != before.attrib:
        raise ValueError("the edit would change more than one element")
    return bom + text.encode("utf-8")


ZIP64_EXTRA = 0x0001


def _portable_extra(extra: bytes) -> bytes:
    """An entry's extra fields (timestamps and the like) without the ZIP64 record.

    ZIP64 sizes and offsets describe where the entry sits in its archive, so the
    writer makes a new one when it needs it. Everything else is kept as is.
    """
    kept, at = [], 0
    while at < len(extra):
        if at + 4 > len(extra):
            raise zipfile.BadZipFile("an entry has a malformed extra field")
        header_id, size = struct.unpack_from("<HH", extra, at)
        end = at + 4 + size
        if end > len(extra):
            raise zipfile.BadZipFile("an entry has a malformed extra field")
        if header_id != ZIP64_EXTRA:
            kept.append(extra[at:end])
        at = end
    return b"".join(kept)


def _clone(info: zipfile.ZipInfo) -> zipfile.ZipInfo:
    """A fresh entry header with the original's name, time, attributes and extra fields."""
    clone = zipfile.ZipInfo(info.filename, date_time=info.date_time)
    clone.compress_type = info.compress_type
    clone.comment = info.comment
    clone.extra = _portable_extra(info.extra)
    clone.create_system = info.create_system
    clone.external_attr = info.external_attr
    clone.internal_attr = info.internal_attr
    clone.file_size = info.file_size  # lets the writer choose ZIP64 the same way
    return clone


def _listing(archive: zipfile.ZipFile, skip: str) -> list[tuple]:
    return [(info.filename, info.file_size, info.CRC, info.date_time, info.external_attr,
             _portable_extra(info.extra)) for info in archive.infolist() if info.filename != skip]


def _replace(partial: Path, path: Path) -> None:
    for attempt in range(REPLACE_TRIES):
        try:
            os.replace(partial, path)
            return
        except PermissionError:
            if attempt == REPLACE_TRIES - 1:
                raise
            time.sleep(1)


def rewrite_book(path: Path, entry_name: str, new_comicinfo: bytes) -> None:
    """Replace one book with a copy whose ComicInfo.xml is ``new_comicinfo``.

    The copy is built beside the book, every other entry streamed across
    unchanged and in order, then checked: the same entries, sizes and CRC-32s,
    and the new ComicInfo bytes. Only then is it flushed and renamed over the
    book. Any failure removes the copy and leaves the book as it was.
    """
    partial = path.with_name(path.name + PARTIAL_SUFFIX)
    partial.unlink(missing_ok=True)
    try:
        with zipfile.ZipFile(path) as source, zipfile.ZipFile(partial, "x") as target:
            target.comment = source.comment
            for info in source.infolist():
                if info.filename == entry_name:
                    target.writestr(_clone(info), new_comicinfo)
                elif info.is_dir():
                    target.writestr(_clone(info), b"")
                else:
                    with source.open(info) as reader, target.open(_clone(info), "w") as writer:
                        shutil.copyfileobj(reader, writer, CHUNK)
        with zipfile.ZipFile(path) as source, zipfile.ZipFile(partial) as target:
            if _listing(target, entry_name) != _listing(source, entry_name):
                raise OSError(f"the rewritten copy of {path} doesn't list the same pages")
            if target.read(entry_name) != new_comicinfo:
                raise OSError(f"the rewritten copy of {path} has the wrong ComicInfo.xml")
        with open(partial, "rb+") as handle:
            os.fsync(handle.fileno())
        _replace(partial, path)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def _read_comicinfo(path: Path) -> tuple[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        info = _comicinfo_entry(archive)
        return info.filename, archive.read(info)


# -------------------------------------------------------------------- plan
def _matches(database: Path, tags: list[str], match: str, field: str | None, root: str | None) -> Iterator[dict]:
    offset = 0
    while True:
        page = tag_index.search(database, tags, field=field, root=root, match=match, limit=PAGE, offset=offset)
        yield from page["books"]
        offset += PAGE
        if offset >= page["total"]:
            return


def _books_per_root(database: Path) -> dict[str, int]:
    db = tag_index.connect(database, readonly=True)
    try:
        return {row[0]: row[1] for row in db.execute("SELECT root, COUNT(*) FROM books GROUP BY root")}
    finally:
        db.close()


def _ops_value(current: str | None, ops: list[dict]) -> str | None:
    """One field's value after every op in order; None if the tags end up as they were."""
    value = current
    for op in ops:
        step = edited_value(value, op["operation"], op["tag"], op.get("new_tag"))
        if step is not None:
            value = step
    return None if tag_index.split_tags(value) == tag_index.split_tags(current) else value


def plan_book(source: Path, root: str, ops: list[dict]) -> tuple[dict | None, str | None]:
    """Plan every op for one book; returns (entry, None) or (None, reason skipped).

    Each op is ``{"operation", "field", "tag", "new_tag"}``, applied in order.
    The entry records the book as it is now (size, modification time and the
    SHA-256 of its ComicInfo), and each field's old and new value.
    """
    try:
        stat = source.stat()
    except OSError:
        return None, "missing on disk"
    try:
        entry_name, payload = _read_comicinfo(source)
        changes = {}
        for field in sorted({op["field"] for op in ops}):
            current = field_value(payload, field)
            value = _ops_value(current, [op for op in ops if op["field"] == field])
            if value is not None:
                changes[field] = {"old": current or "", "new": value}
        if not changes:
            return None, "already as asked"
        new_payload = edit_payload(payload, changes)
    except ARCHIVE_ERRORS + XML_ERRORS as exc:
        return None, f"ComicInfo.xml can't be edited: {exc}"
    return {
        "source": str(source),
        "root": root,
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "entry": entry_name,
        "comicinfo_sha256": _sha256(payload),
        "new_sha256": _sha256(new_payload),
        "changes": changes,
    }, None


def edit_payload(payload: bytes, changes: dict[str, dict]) -> bytes:
    """ComicInfo bytes with each field set to its planned new value, fields in name order."""
    for field in sorted(changes):
        payload = rewrite_comicinfo(payload, field, changes[field]["new"])
    return payload


def entry_changes(plan: dict, entry: dict) -> dict[str, dict]:
    """An entry's changes by field; a one-field plan's entries carry only old/new values."""
    if "changes" in entry:
        return entry["changes"]
    return {plan["field"]: {"old": entry["old_value"], "new": entry["new_value"]}}


def backup_notes(index: Path, per_root: Counter) -> list[str]:
    """Libraries where the edit changes over 10% of the books, with what that means for the backup."""
    totals = _books_per_root(index)
    return [
        f"{count:,} of {totals[library]:,} books in {library} change ({count / totals[library]:.0%}). "
        "The nightly backup stops when over 10% of a library would go to holding: "
        "after checking, run it once with -Force."
        for library, count in sorted(per_root.items())
        if totals.get(library) and count / totals[library] > BACKUP_HOLD_SHARE
    ]


def plan_digest(plan: dict) -> str:
    """SHA-256 over everything apply acts on (not timestamps or skipped books)."""
    material = {key: plan[key] for key in ("contract", "operation", "tag", "new_tag", "field", "entries")}
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def build_plan(
    index: str | Path,
    search_tags: list[str] | None,
    *,
    operation: str,
    tag: str,
    new_tag: str | None = None,
    field: str = "tags",
    match: str = "exact",
    search_field: str | None = None,
    root: str | None = None,
) -> dict:
    """Plan one tag edit over a tag search. Reads only.

    With no search tags, a remove or rename edits every book that has the tag
    in that field. An add needs a search.
    """
    if operation not in OPERATIONS:
        raise ValueError(f"operation must be one of {OPERATIONS}")
    if field not in ELEMENTS:
        raise ValueError(f"field must be one of {tuple(ELEMENTS)}")
    tag = clean_tag(tag)
    if operation == "rename":
        new_tag = clean_tag(new_tag or "")
    elif new_tag is not None:
        raise ValueError("only a rename takes a new tag")
    if not search_tags:
        if operation == "add":
            raise ValueError("an add needs --tag to choose the books")
        search_tags, search_field, match = [tag], field, "exact"
    index = Path(index)
    ops = [{"operation": operation, "field": field, "tag": tag, "new_tag": new_tag}]
    entries: list[dict] = []
    skipped: list[dict] = []
    per_root: Counter = Counter()
    for book in _matches(index, search_tags, match, search_field, root):
        source = Path(book["path"])
        try:
            stat = source.stat()
        except OSError:
            skipped.append({"source": str(source), "reason": "missing on disk (index is stale)"})
            continue
        if (stat.st_size, stat.st_mtime_ns) != (book["file_size"], book["modified_time_ns"]):
            skipped.append({"source": str(source), "reason": "changed since it was indexed"})
            continue
        entry, reason = plan_book(source, book["root"], ops)
        if entry is None:
            skipped.append({"source": str(source), "reason": reason})
            continue
        entries.append(entry)
        per_root[book["root"]] += 1
    notes = backup_notes(index, per_root)
    plan = {
        "contract": PLAN_CONTRACT,
        "created_at": _utc_now(),
        "index": str(index),
        "search": {"tags": list(search_tags), "match": match, "field": search_field, "root": root},
        "operation": operation,
        "tag": tag,
        "new_tag": new_tag,
        "field": field,
        "entries": entries,
        "skipped": skipped,
        "bytes": sum(entry["size"] for entry in entries),
        "backup_notes": notes,
    }
    plan["digest"] = plan_digest(plan)
    return plan


def load_plan(path: str | Path) -> dict:
    plan = json.loads(Path(path).read_text(encoding="utf-8"))
    if plan.get("contract") != PLAN_CONTRACT:
        raise Refused(f"{path} is not a {PLAN_CONTRACT} plan")
    return plan


def _check_plan(plan_path: Path, expect_digest: str, expect_count: int) -> dict:
    plan = load_plan(plan_path)
    digest = plan_digest(plan)
    if digest != plan.get("digest"):
        raise Refused("the plan file was edited after it was made (digest mismatch)")
    if expect_digest != digest:
        raise Refused(f"--expect-digest does not match this plan ({digest})")
    if expect_count != len(plan["entries"]):
        raise Refused(f"--expect-count does not match this plan ({len(plan['entries'])} books)")
    return plan


def _refresh_index(plan: dict, indexes: list[int]) -> str:
    """Re-read the edited books into the tag index, and only those."""
    if not indexes:
        return "nothing to refresh"
    try:
        db = tag_index.connect(plan["index"])
        try:
            with dal.transaction(db):
                for i in indexes:
                    entry = plan["entries"][i]
                    path = Path(entry["source"])
                    tag_index._store_book(db, Path(entry["root"]), path, path.stat())
        finally:
            db.close()
    except Exception as exc:  # the edit stands; a stale row only makes a later plan skip that book
        return f"failed ({type(exc).__name__}: {exc}); run the tag index update"
    return f"updated {len(indexes)} books"


# ------------------------------------------------------------------- apply
def apply_plan(plan_path: str | Path, *, expect_digest: str, expect_count: int, progress=None) -> dict:
    """Carry out a checked plan; ``progress(done, total)`` is called after each book."""
    plan_path = Path(plan_path)
    plan = _check_plan(plan_path, expect_digest, expect_count)
    journal = Journal(journal_path(plan_path))
    records = journal.records()
    if any(r["step"] in ("restored", "restore_skipped") for r in records):
        # Undo marks books as restored; an edit after that would be one it skips.
        raise Refused("this plan has been undone; make a new plan to edit these books again")
    edited = {r["index"] for r in records if r["step"] == "edited"}
    intents = {r["index"] for r in records if r["step"] == "intent"}
    summary = {"edited": 0, "already_done": 0, "skipped": 0}
    touched: list[int] = []

    def skip(index: int, reason: str) -> None:
        journal.write(index=index, step="skipped", reason=reason)
        summary["skipped"] += 1

    total = len(plan["entries"])
    for index, entry in enumerate(plan["entries"]):
        if progress and index:
            progress(index, total)
        if index in edited:
            summary["already_done"] += 1
            touched.append(index)  # re-read: the run may have stopped before the index refresh
            continue
        source = Path(entry["source"])
        source.with_name(source.name + PARTIAL_SUFFIX).unlink(missing_ok=True)
        try:
            stat = source.stat()
            entry_name, payload = _read_comicinfo(source)
        except ARCHIVE_ERRORS + XML_ERRORS as exc:
            skip(index, f"unreadable: {exc}")
            continue
        if index in intents and _sha256(payload) == entry["new_sha256"]:
            # The replace happened; only its journal line was lost.
            journal.write(index=index, step="edited", size=stat.st_size, mtime_ns=stat.st_mtime_ns)
            summary["edited"] += 1
            touched.append(index)
            continue
        if ((stat.st_size, stat.st_mtime_ns) != (entry["size"], entry["mtime_ns"])
                or _sha256(payload) != entry["comicinfo_sha256"] or entry_name != entry["entry"]):
            skip(index, "changed since planning")
            continue
        try:
            new_payload = edit_payload(payload, entry_changes(plan, entry))
        except XML_ERRORS as exc:
            skip(index, f"the edit can't be made: {exc}")
            continue
        if _sha256(new_payload) != entry["new_sha256"]:
            skip(index, "the edit no longer comes out as planned")
            continue
        if index not in intents:
            journal.write(index=index, step="intent", entry=entry_name,
                          original=base64.b64encode(payload).decode("ascii"))
        try:
            rewrite_book(source, entry_name, new_payload)
        except ARCHIVE_ERRORS as exc:
            skip(index, f"not rewritten, book unchanged: {exc}")
            continue
        after = source.stat()
        journal.write(index=index, step="edited", size=after.st_size, mtime_ns=after.st_mtime_ns)
        summary["edited"] += 1
        touched.append(index)
    if progress:
        progress(total, total)
    summary["index"] = _refresh_index(plan, touched)
    return summary


# -------------------------------------------------------------------- undo
def undo_plan(plan_path: str | Path) -> dict:
    """Put back the original ComicInfo.xml of every book apply edited, newest first."""
    plan_path = Path(plan_path)
    plan = load_plan(plan_path)
    journal = Journal(journal_path(plan_path))
    records = journal.records()
    originals = {r["index"]: r for r in records if r["step"] == "intent"}
    restored = {r["index"] for r in records if r["step"] == "restored"}
    counts = {"restored": 0, "already_restored": 0, "skipped": 0}
    touched: list[int] = []
    # Every book apply started on, newest first: a crash can come after a swap
    # and before its "edited" line, and the new ComicInfo still shows it.
    for index in reversed(list(originals)):
        if index in restored:
            counts["already_restored"] += 1
            touched.append(index)  # re-read: the run may have stopped before the index refresh
            continue
        entry = plan["entries"][index]
        source = Path(entry["source"])
        original = base64.b64decode(originals[index]["original"])
        try:
            entry_name, payload = _read_comicinfo(source)
            digest = _sha256(payload)
            if digest != entry["new_sha256"]:
                if digest == entry["comicinfo_sha256"]:
                    # Already the original: apply stopped before replacing it, or an
                    # undo put it back and stopped before recording that.
                    journal.write(index=index, step="restored")
                    counts["already_restored"] += 1
                    touched.append(index)
                    continue
                raise ValueError("changed since the edit")
            rewrite_book(source, entry_name, original)
        except ARCHIVE_ERRORS + XML_ERRORS as exc:
            journal.write(index=index, step="restore_skipped", reason=str(exc))
            counts["skipped"] += 1
            continue
        journal.write(index=index, step="restored")
        counts["restored"] += 1
        touched.append(index)
    counts["index"] = _refresh_index(plan, touched)
    return counts


# --------------------------------------------------------------------- CLI
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m comic_automation.library.tag_edit",
        description="Add, remove or rename one tag in every book a tag search finds.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="plan an edit (reads only)")
    plan.add_argument("--index", required=True, help="the tag index (tag_index.sqlite3)")
    plan.add_argument("--tag", action="append", default=[],
                      help="search tag choosing the books; repeat for AND. "
                           "Optional for --remove and --rename (default: books with that tag)")
    plan.add_argument("--match", choices=tag_index.MATCH_MODES, default="exact")
    plan.add_argument("--search-field", choices=tag_index.TAG_FIELDS)
    plan.add_argument("--root", help="only books in this library root")
    change = plan.add_mutually_exclusive_group(required=True)
    change.add_argument("--add", metavar="TAG")
    change.add_argument("--remove", metavar="TAG")
    change.add_argument("--rename", nargs=2, metavar=("OLD", "NEW"))
    plan.add_argument("--field", choices=tuple(ELEMENTS), default="tags", help="the ComicInfo field to edit")
    plan.add_argument("--out", required=True, help="plan file to write")

    apply = sub.add_parser("apply", help="carry out a plan (stop the watcher and Camelia first)")
    apply.add_argument("--plan", required=True)
    apply.add_argument("--expect-digest", required=True)
    apply.add_argument("--expect-count", required=True, type=int)

    undo = sub.add_parser("undo", help="put back the original ComicInfo of every book a plan edited")
    undo.add_argument("--plan", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "plan":
            out = Path(args.out)
            if out.exists():
                raise Refused(f"{out} already exists; plans are never overwritten")
            if args.add:
                operation, tag, new_tag = "add", args.add, None
            elif args.remove:
                operation, tag, new_tag = "remove", args.remove, None
            else:
                operation, (tag, new_tag) = "rename", args.rename
            plan = build_plan(args.index, args.tag, operation=operation, tag=tag, new_tag=new_tag,
                              field=args.field, match=args.match, search_field=args.search_field, root=args.root)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")
            print(json.dumps({"plan": str(out), "books": len(plan["entries"]), "bytes": plan["bytes"],
                              "skipped": len(plan["skipped"]), "digest": plan["digest"]}))
            for note in plan["backup_notes"]:
                print(f"Note: {note}", file=sys.stderr)
            print(f'To apply, stop the watcher and Camelia, then run: python -m comic_automation.library.tag_edit '
                  f'apply --plan "{out}" --expect-digest {plan["digest"]} --expect-count {len(plan["entries"])}',
                  file=sys.stderr)
        elif args.command == "apply":
            print(json.dumps(apply_plan(args.plan, expect_digest=args.expect_digest,
                                        expect_count=args.expect_count), ensure_ascii=False))
        else:
            print(json.dumps(undo_plan(args.plan), ensure_ascii=False))
    except (Refused, ValueError, FileNotFoundError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
