"""Move or quarantine every book a tag search finds: plan, then apply.

Two steps, like the repository's other destructive tools:

``plan``
    Read-only. Runs the tag search against the tag index, re-checks each
    file on disk, and writes a plan file listing every book with its size and
    modification time and where it will go. Books that are gone, changed since
    indexing, or whose destination is already taken are listed as skipped,
    not planned. The plan's digest and count are printed.

``apply``
    Carries out one plan. Refuses unless ``--expect-digest`` and
    ``--expect-count`` match the plan file and the operator attests that the
    watcher and Camelia are stopped (``--attest-quiescent``). Every book is
    re-checked just before it moves; one that changed is skipped, not moved.
    Each step is appended to ``<plan>.journal.jsonl`` and flushed to disk
    before the next one, so a rerun after a crash resumes and ``undo`` can
    put every moved book back.

``undo``
    Moves back every book the journal records as moved, newest first.

Actions:

* ``quarantine``: books go to ``<quarantine dir>\\<library name>\\<path below
  the library>``. A different drive (X: to F:) is a copy, a SHA-256
  comparison of both copies, then removal of the original.
* ``move``: books go to the same relative path under another library root,
  by rename (the same drive only).

The nightly X: to F: backup mirrors each library into
``<mirror root>\\<library name>``. When a mirror root is given, each book's
backup copy goes with it (to ``_backup-mirror`` inside the quarantine, or to
the new relative path for a move). Otherwise the next backup run would see
every moved book as deleted and trip its "over 10% held" guard.

Nothing here deletes a file without first holding a verified copy of it, and
nothing overwrites: a destination that exists is skipped.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Iterator

from comic_automation.library import tag_index

PLAN_CONTRACT = "tag-bulk-plan-v1"
ACTIONS = ("quarantine", "move")
MIRROR_DIR = "_backup-mirror"
PAGE = 1000
CHUNK = 1024 * 1024


class Refused(RuntimeError):
    """A precondition failed; nothing was changed."""


# ----------------------------------------------------------------- helpers
def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _same_drive(a: Path, b: Path) -> bool:
    return PureWindowsPath(a).drive.lower() == PureWindowsPath(b).drive.lower()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def _below(path: Path, root: Path) -> Path:
    """``path`` relative to ``root``, refusing anything outside it."""
    try:
        return Path(os.path.normcase(os.path.abspath(path))).relative_to(
            os.path.normcase(os.path.abspath(root)))
    except ValueError:
        raise Refused(f"{path} is not under its library root {root}") from None


def _relative_exact(path: Path, root: Path) -> Path:
    """Like `_below` but keeps the original spelling of the relative part."""
    below = _below(path, root)
    return Path(*Path(path).parts[-len(below.parts):])


def plan_digest(plan: dict) -> str:
    """SHA-256 over everything apply acts on (not timestamps or skipped books)."""
    material = {key: plan[key] for key in ("contract", "action", "destination", "mirror_root", "entries")}
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


# -------------------------------------------------------------------- plan
def _matches(database: Path, tags: list[str], match: str, field: str | None, root: str | None) -> Iterator[dict]:
    offset = 0
    while True:
        page = tag_index.search(database, tags, field=field, root=root, match=match, limit=PAGE, offset=offset)
        yield from page["books"]
        offset += PAGE
        if offset >= page["total"]:
            return


def build_plan(
    database: str | Path,
    tags: list[str],
    *,
    action: str,
    destination: str | Path,
    match: str = "exact",
    field: str | None = None,
    root: str | None = None,
    mirror_root: str | Path | None = None,
) -> dict:
    """Plan the action for every book the search finds. Reads only."""
    if action not in ACTIONS:
        raise Refused(f"action must be one of {ACTIONS}")
    destination = Path(destination)
    if not destination.is_absolute():
        raise Refused("the destination must be an absolute path")
    if action == "move" and not destination.is_dir():
        raise Refused(f"move destination {destination} must be an existing library root")
    mirror = Path(mirror_root) if mirror_root else None
    if mirror is not None and not mirror.is_dir():
        raise Refused(f"mirror root {mirror} does not exist")

    entries: list[dict] = []
    skipped: list[dict] = []
    targets: set[str] = set()
    for book in _matches(Path(database), tags, match, field, root):
        source, library = Path(book["path"]), Path(book["root"])
        relative = _relative_exact(source, library)
        if action == "quarantine":
            target = destination / library.name / relative
            mirror_target = destination / MIRROR_DIR / library.name / relative
        else:
            if os.path.normcase(str(library)) == os.path.normcase(str(destination)):
                skipped.append({"source": str(source), "reason": "already in the destination library"})
                continue
            if not _same_drive(source, destination):
                skipped.append({"source": str(source), "reason": "move is same-drive only"})
                continue
            target = destination / relative
            mirror_target = mirror / destination.name / relative if mirror else None
        mirror_source = mirror / library.name / relative if mirror else None

        try:
            info = source.stat()
        except OSError:
            skipped.append({"source": str(source), "reason": "missing on disk (index is stale)"})
            continue
        if info.st_size != book["file_size"]:
            skipped.append({"source": str(source), "reason": "changed since it was indexed"})
            continue
        key = os.path.normcase(str(target))
        if target.exists() or key in targets:
            skipped.append({"source": str(source), "reason": f"destination already taken: {target}"})
            continue
        targets.add(key)
        entry = {"source": str(source), "size": info.st_size, "mtime_ns": info.st_mtime_ns, "target": str(target),
                 "mirror_source": None, "mirror_target": None}
        if mirror_source is not None and mirror_target is not None and mirror_source.is_file():
            entry["mirror_source"], entry["mirror_target"] = str(mirror_source), str(mirror_target)
        entries.append(entry)

    plan = {
        "contract": PLAN_CONTRACT,
        "created_at": _utc_now(),
        "query": {"tags": tags, "match": match, "field": field, "root": root},
        "action": action,
        "destination": str(destination),
        "mirror_root": str(mirror) if mirror else None,
        "entries": entries,
        "skipped": skipped,
        "bytes": sum(entry["size"] for entry in entries),
    }
    plan["digest"] = plan_digest(plan)
    return plan


def load_plan(path: str | Path) -> dict:
    plan = json.loads(Path(path).read_text(encoding="utf-8"))
    if plan.get("contract") != PLAN_CONTRACT:
        raise Refused(f"{path} is not a {PLAN_CONTRACT} plan")
    if plan.get("action") not in ACTIONS:
        raise Refused(f"{path} has an unknown action")
    return plan


# ----------------------------------------------------------------- journal
class Journal:
    """Append-only JSON lines, each flushed and fsynced before returning."""

    def __init__(self, path: Path):
        self.path = path

    def records(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def write(self, **record) -> None:
        record["at"] = _utc_now()
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())


def journal_path(plan_path: str | Path) -> Path:
    return Path(str(plan_path) + ".journal.jsonl")


# ------------------------------------------------------------------- moves
def _transfer(source: Path, target: Path) -> None:
    """Move one file without overwriting, verifying a cross-drive copy.

    Same drive: one rename, which fails if the target exists. Other drive:
    copy to ``<target>.partial``, flush it, compare SHA-256 of both, rename
    into place, then remove the source. A failure before the removal leaves
    the source untouched.
    """
    if target.exists():
        raise Refused(f"destination already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if _same_drive(source, target):
        os.rename(source, target)
        return
    partial = target.with_name(target.name + ".partial")
    stat = source.stat()
    try:
        with open(source, "rb") as src, open(partial, "xb") as dst:
            for block in iter(lambda: src.read(CHUNK), b""):
                dst.write(block)
            dst.flush()
            os.fsync(dst.fileno())
        os.utime(partial, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        if _sha256(partial) != _sha256(source):
            raise Refused(f"copy of {source} does not match the original")
        os.rename(partial, target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    os.unlink(source)


@dataclass
class ApplySummary:
    moved: int = 0
    already_done: int = 0
    skipped: int = 0
    mirror_moved: int = 0
    mirror_missing: int = 0
    emptied_folders: list[str] | None = None

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def _check_plan(plan_path: Path, expect_digest: str, expect_count: int, attest_quiescent: bool) -> dict:
    plan = load_plan(plan_path)
    digest = plan_digest(plan)
    if digest != plan.get("digest"):
        raise Refused("the plan file was edited after it was made (digest mismatch)")
    if expect_digest != digest:
        raise Refused(f"--expect-digest does not match this plan ({digest})")
    if expect_count != len(plan["entries"]):
        raise Refused(f"--expect-count does not match this plan ({len(plan['entries'])} books)")
    if not attest_quiescent:
        raise Refused("stop the watcher and Camelia first, then pass --attest-quiescent")
    return plan


def _finish_interrupted(source: Path, target: Path, size: int | None) -> bool:
    """Complete a step a crash interrupted after its intent was journalled.

    True when the book is now at ``target`` only. ``size`` is the planned
    size, or None for a backup copy (not sized in the plan). A same-drive rename either
    happened or not; a cross-drive copy may have reached ``target`` with the
    source still present, in which case the source is removed only if both
    hash the same. A leftover ``.partial`` is discarded.
    """
    target.with_name(target.name + ".partial").unlink(missing_ok=True)
    if not target.is_file() or (size is not None and target.stat().st_size != size):
        return False
    if source.exists():
        if _sha256(source) != _sha256(target):
            return False
        os.unlink(source)
    return True


def apply_plan(plan_path: str | Path, *, expect_digest: str, expect_count: int,
               attest_quiescent: bool) -> ApplySummary:
    plan_path = Path(plan_path)
    plan = _check_plan(plan_path, expect_digest, expect_count, attest_quiescent)
    journal = Journal(journal_path(plan_path))
    steps: dict[int, set[str]] = {}
    for record in journal.records():
        steps.setdefault(record["index"], set()).add(record["step"])
    summary = ApplySummary()
    touched: set[Path] = set()

    for index, entry in enumerate(plan["entries"]):
        seen = steps.get(index, set())
        source, target = Path(entry["source"]), Path(entry["target"])
        if "moved" in seen:
            summary.already_done += 1
        elif "skipped" in seen:
            summary.skipped += 1
            continue
        elif "intent" in seen and _finish_interrupted(source, target, entry["size"]):
            journal.write(index=index, step="moved", source=str(source), target=str(target), recovered=True)
            summary.moved += 1
            touched.add(source.parent)
        else:
            try:
                info = source.stat()
            except OSError:
                info = None
            if info is None or (info.st_size, info.st_mtime_ns) != (entry["size"], entry["mtime_ns"]):
                journal.write(index=index, step="skipped", reason="missing or changed since planning")
                summary.skipped += 1
                continue
            if target.exists():
                journal.write(index=index, step="skipped", reason="destination now taken")
                summary.skipped += 1
                continue
            journal.write(index=index, step="intent", source=str(source), target=str(target))
            _transfer(source, target)
            journal.write(index=index, step="moved", source=str(source), target=str(target))
            summary.moved += 1
            touched.add(source.parent)

        # The backup copy follows only a book that really moved, as its own
        # journalled step, so a crash between the two is finished on rerun.
        if not entry["mirror_source"] or seen & {"mirror_moved", "mirror_missing"}:
            continue
        mirror_source, mirror_target = Path(entry["mirror_source"]), Path(entry["mirror_target"])
        if "mirror_intent" in seen and _finish_interrupted(mirror_source, mirror_target, None):
            journal.write(index=index, step="mirror_moved", source=str(mirror_source),
                          target=str(mirror_target), recovered=True)
            summary.mirror_moved += 1
        elif mirror_source.is_file() and not mirror_target.exists():
            journal.write(index=index, step="mirror_intent", source=str(mirror_source), target=str(mirror_target))
            _transfer(mirror_source, mirror_target)
            journal.write(index=index, step="mirror_moved", source=str(mirror_source), target=str(mirror_target))
            summary.mirror_moved += 1
        else:
            journal.write(index=index, step="mirror_missing", source=str(mirror_source))
            summary.mirror_missing += 1

    # Folders this run left without any book are reported, never deleted:
    # they can still hold series.json or covers the operator may want.
    summary.emptied_folders = sorted(
        str(folder) for folder in touched
        if folder.is_dir() and not any(p.suffix.lower() == ".cbz" for p in folder.iterdir()))
    return summary


def undo_plan(plan_path: str | Path, *, attest_quiescent: bool) -> dict:
    """Move back everything the journal records as moved, newest first."""
    if not attest_quiescent:
        raise Refused("stop the watcher and Camelia first, then pass --attest-quiescent")
    plan_path = Path(plan_path)
    load_plan(plan_path)
    journal = Journal(journal_path(plan_path))
    records = journal.records()
    restored = {(r["step"], r["index"]) for r in records if r["step"].startswith("restored")}
    counts = {"restored": 0, "mirror_restored": 0, "skipped": 0}
    for record in reversed(records):
        if record["step"] not in ("moved", "mirror_moved"):
            continue
        undo_step = "restored" if record["step"] == "moved" else "mirror_restored"
        if (undo_step, record["index"]) in restored:
            continue
        source, target = Path(record["source"]), Path(record["target"])
        if not target.is_file() or source.exists():
            journal.write(index=record["index"], step="restore_skipped", source=str(source),
                          reason="moved copy missing or original path taken")
            counts["skipped"] += 1
            continue
        _transfer(target, source)
        journal.write(index=record["index"], step=undo_step, source=str(source), target=str(target))
        counts[undo_step] += 1
    return counts


# --------------------------------------------------------------------- CLI
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m comic_automation.library.tag_bulk", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="plan a move or quarantine (reads only)")
    plan.add_argument("--index", required=True, help="tag index database")
    plan.add_argument("--tag", action="append", required=True)
    plan.add_argument("--match", choices=tag_index.MATCH_MODES, default="exact")
    plan.add_argument("--field", choices=tag_index.TAG_FIELDS)
    plan.add_argument("--root", help="only books in this library root")
    plan.add_argument("--action", choices=ACTIONS, required=True)
    plan.add_argument("--destination", required=True,
                      help=r"quarantine folder (e.g. F:\_quarantine\tag-ai-2026-12-22) or library root to move into")
    # Required either way: forgetting the backup copies is the mistake that
    # trips the nightly backup's guards, so it has to be a stated choice.
    mirror = plan.add_mutually_exclusive_group(required=True)
    mirror.add_argument("--mirror-root", help=r"backup mirror whose copies move too (F:\comics-backup)")
    mirror.add_argument("--no-mirror", action="store_true", help="no backup mirror holds these libraries")
    plan.add_argument("--out", required=True, help="plan file to write")

    apply = sub.add_parser("apply", help="carry out a plan")
    apply.add_argument("--plan", required=True)
    apply.add_argument("--expect-digest", required=True)
    apply.add_argument("--expect-count", required=True, type=int)
    apply.add_argument("--attest-quiescent", action="store_true",
                       help="the watcher and Camelia are stopped")

    undo = sub.add_parser("undo", help="move back everything a plan's journal moved")
    undo.add_argument("--plan", required=True)
    undo.add_argument("--attest-quiescent", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "plan":
            out = Path(args.out)
            if out.exists():
                raise Refused(f"{out} already exists; plans are never overwritten")
            plan = build_plan(args.index, args.tag, action=args.action, destination=args.destination,
                              match=args.match, field=args.field, root=args.root, mirror_root=args.mirror_root)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")
            print(json.dumps({"plan": str(out), "books": len(plan["entries"]), "bytes": plan["bytes"],
                              "skipped": len(plan["skipped"]), "digest": plan["digest"]}))
            print(f'To apply: python -m comic_automation.library.tag_bulk apply --plan "{out}" '
                  f'--expect-digest {plan["digest"]} --expect-count {len(plan["entries"])} --attest-quiescent',
                  file=sys.stderr)
        elif args.command == "apply":
            summary = apply_plan(args.plan, expect_digest=args.expect_digest, expect_count=args.expect_count,
                                 attest_quiescent=args.attest_quiescent)
            print(json.dumps(summary.as_dict(), ensure_ascii=False))
        else:
            print(json.dumps(undo_plan(args.plan, attest_quiescent=args.attest_quiescent)))
    except (Refused, ValueError, FileNotFoundError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
