"""Read-only index of ComicInfo tags across library roots, for tag search.

The index answers "which books carry this tag?" in milliseconds instead of
re-reading 79,000 archives. It lives in its own SQLite file, never in the
production database: it is a disposable cache that a full rebuild recreates
(about 7 minutes for X:\\Comix plus X:\\Manga, measured 2026-12-22 at 5.2 ms
per book over 400 sampled books), so it carries no migration history and no
operational state.

Library files are only read. An update walks each root, compares every
CBZ's size and mtime with the stored row, and re-reads ComicInfo only for new
or changed books; rows for books that disappeared from a scanned root are
dropped. Roots that were not scanned in this run are left untouched, so a
partial update never forgets another library.

Tags come from the ComicInfo ``Tags`` and ``Genre`` fields, split on commas
and semicolons. Matching is case-insensitive and whitespace-normalised
(:func:`tag_key`), so ``"Big  Breasts"`` and ``"big breasts"`` are one tag.
Other list fields (Characters, Teams, ...) are not indexed yet: the shared
reader (:func:`comic_automation.archive.inspection.inspect_cbz`) does not
parse them.

A book that changes while it is being read is not stored (its size or mtime
differs before and after the read); the next update picks it up. The index is
therefore a snapshot that may lag the library, and anything that acts on its
results must re-check each file first.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator, Sequence

from comic_automation.archive.inspection import ArchiveInspectionError, inspect_cbz
from comic_automation.database import dal
from comic_automation.library.exclusions import iter_paths_excluding_directories

TAG_FIELDS = ("tags", "genre")
MATCH_MODES = ("exact", "contains")
_SEPARATORS = re.compile(r"[,;]")
_WHITESPACE = re.compile(r"\s+")
COMMIT_EVERY = 500

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE COLLATE NOCASE,
    root TEXT NOT NULL COLLATE NOCASE,
    file_size INTEGER NOT NULL,
    modified_time_ns INTEGER NOT NULL,
    status TEXT NOT NULL,
    page_count INTEGER,
    comic_info_error TEXT,
    title TEXT,
    series TEXT,
    tags TEXT,
    genre TEXT,
    indexed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS books_root ON books(root);
CREATE TABLE IF NOT EXISTS book_tags (
    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    field TEXT NOT NULL CHECK (field IN ('tags', 'genre')),
    tag TEXT NOT NULL,
    tag_key TEXT NOT NULL,
    PRIMARY KEY (book_id, field, tag_key)
);
CREATE INDEX IF NOT EXISTS book_tags_key ON book_tags(tag_key);
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    roots TEXT NOT NULL,
    seen INTEGER NOT NULL DEFAULT 0,
    added INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL DEFAULT 0,
    removed INTEGER NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    unstable INTEGER NOT NULL DEFAULT 0
);
"""


def tag_key(tag: str) -> str:
    """Matching key for a tag: case-folded, inner whitespace collapsed."""
    return _WHITESPACE.sub(" ", tag).strip().casefold()


def split_tags(raw: str | None) -> list[str]:
    """Split a ComicInfo list field into display tags, first spelling wins.

    Commas are the library convention; semicolons are accepted because some
    sources use them. Empty pieces are dropped and duplicates (by
    :func:`tag_key`) keep their first spelling.
    """
    tags: list[str] = []
    seen: set[str] = set()
    for piece in _SEPARATORS.split(raw or ""):
        display = _WHITESPACE.sub(" ", piece).strip()
        key = display.casefold()
        if display and key not in seen:
            seen.add(key)
            tags.append(display)
    return tags


def connect(database: str | Path, *, readonly: bool = False) -> sqlite3.Connection:
    """Open the index under the repository connection policy (:mod:`dal`).

    The writable mode creates the file and schema if needed. The read-only
    mode refuses a missing file instead of creating an empty index, so a
    search against the wrong path fails rather than reporting no books.
    """
    db = dal.open_connection(database, readonly=readonly)
    if not readonly:
        db.executescript(SCHEMA)
    return db


@dataclass
class UpdateSummary:
    roots: list[str]
    seen: int = 0
    added: int = 0
    updated: int = 0
    removed: int = 0
    errors: int = 0
    unstable: int = 0
    seconds: float = 0.0

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def iter_library_cbz(root: Path, excluded_directories: Iterable[str] = ()) -> Iterator[Path]:
    """CBZ files under ``root``, skipping Syncthing and excluded directories."""
    for path in iter_paths_excluding_directories(root, excluded_directories=excluded_directories):
        if path.suffix.casefold() == ".cbz" and path.is_file():
            yield path


def _store_book(db: sqlite3.Connection, root: Path, path: Path, stat: os.stat_result) -> str:
    """Read one book and upsert its row and tags. Returns status stored or 'unstable'."""
    comic = None
    error = None
    page_count = None
    try:
        inspection = inspect_cbz(path, verify_crc=False)
        status = inspection.status
        page_count = inspection.page_count
        comic = inspection.comic_info
        if inspection.comic_info_error:
            error = inspection.comic_info_error
    except (ArchiveInspectionError, OSError) as exc:
        status, error = "error", f"{type(exc).__name__}: {exc}"
    try:
        after = path.stat()
    except OSError:
        return "unstable"
    # The archive changed (or was replaced) while it was being read: what was
    # parsed may belong to neither version, so nothing is stored.
    if (after.st_size, after.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
        return "unstable"
    tags = comic.tags if comic else None
    genre = comic.genre if comic else None
    row = db.execute(
        """INSERT INTO books(path, root, file_size, modified_time_ns, status, page_count,
                             comic_info_error, title, series, tags, genre, indexed_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(path) DO UPDATE SET
             root=excluded.root, file_size=excluded.file_size,
             modified_time_ns=excluded.modified_time_ns, status=excluded.status,
             page_count=excluded.page_count, comic_info_error=excluded.comic_info_error,
             title=excluded.title, series=excluded.series, tags=excluded.tags,
             genre=excluded.genre, indexed_at=excluded.indexed_at
           RETURNING id""",
        (str(path), str(root), stat.st_size, stat.st_mtime_ns, status, page_count, error,
         comic.title if comic else None, comic.series if comic else None, tags, genre, _utc_now()),
    ).fetchone()
    book_id = row["id"]
    db.execute("DELETE FROM book_tags WHERE book_id=?", (book_id,))
    for field, raw in (("tags", tags), ("genre", genre)):
        for tag in split_tags(raw):
            db.execute(
                "INSERT OR IGNORE INTO book_tags(book_id, field, tag, tag_key) VALUES (?,?,?,?)",
                (book_id, field, tag, tag_key(tag)),
            )
    return status


def _store_batch(
    db: sqlite3.Connection,
    root: Path,
    changed: list[tuple[Path, os.stat_result, bool]],
    summary: UpdateSummary,
) -> None:
    """Read and store one batch of new or changed books in one transaction."""
    if not changed:
        return
    with dal.transaction(db):
        for path, stat, is_new in changed:
            status = _store_book(db, root, path, stat)
            if status == "unstable":
                # A known book keeps its last good row and a new one is not
                # added yet; either is re-read once it stops changing.
                summary.unstable += 1
                continue
            if status == "error":
                summary.errors += 1
            if is_new:
                summary.added += 1
            else:
                summary.updated += 1


def update_index(
    database: str | Path,
    roots: Sequence[str | Path],
    *,
    excluded_directories: Iterable[str] = (),
    progress=None,
) -> UpdateSummary:
    """Bring the index up to date for ``roots``; library files are only read."""
    started = time.perf_counter()
    root_paths = [Path(root) for root in roots]
    for root in root_paths:
        if not root.is_dir():
            raise FileNotFoundError(f"Library root is not a directory: {root}")
    summary = UpdateSummary(roots=[str(root) for root in root_paths])
    db = connect(database)
    try:
        with dal.transaction(db):
            scan_id = db.execute(
                "INSERT INTO scans(started_at, roots) VALUES (?, ?)",
                (_utc_now(), json.dumps(summary.roots)),
            ).lastrowid
        for root in root_paths:
            known = {
                row["path"].casefold(): (row["file_size"], row["modified_time_ns"], row["status"])
                for row in db.execute(
                    "SELECT path, file_size, modified_time_ns, status FROM books WHERE root=?", (str(root),))
            }
            seen: set[str] = set()
            changed: list[tuple[Path, os.stat_result, bool]] = []
            for path in iter_library_cbz(root, excluded_directories):
                try:
                    stat = path.stat()
                except OSError:
                    continue
                key = str(path).casefold()
                seen.add(key)
                summary.seen += 1
                previous = known.get(key)
                # A book that couldn't be read last time is read again: fixing
                # its permissions changes neither its size nor its date.
                if previous and previous[:2] == (stat.st_size, stat.st_mtime_ns) and previous[2] != "error":
                    continue
                changed.append((path, stat, previous is None))
                if len(changed) >= COMMIT_EVERY:
                    _store_batch(db, root, changed, summary)
                    changed = []
                    if progress:
                        progress(summary)
            _store_batch(db, root, changed, summary)
            gone = [path for path in known if path not in seen]
            with dal.transaction(db):
                for path in gone:
                    db.execute("DELETE FROM books WHERE path=? COLLATE NOCASE", (path,))
            summary.removed += len(gone)
        summary.seconds = round(time.perf_counter() - started, 1)
        with dal.transaction(db):
            db.execute(
                """UPDATE scans SET finished_at=?, seen=?, added=?, updated=?, removed=?,
                                    errors=?, unstable=? WHERE id=?""",
                (_utc_now(), summary.seen, summary.added, summary.updated, summary.removed,
                 summary.errors, summary.unstable, scan_id),
            )
    finally:
        db.close()
    return summary


def search(
    database: str | Path,
    tags: Sequence[str],
    *,
    field: str | None = None,
    root: str | None = None,
    match: str = "exact",
    limit: int = 200,
    offset: int = 0,
) -> dict:
    """Books carrying every tag in ``tags`` (AND), ordered by path.

    ``match="contains"`` matches any tag whose key contains the given text,
    so ``ai generated`` also finds ``Other: AI Generated``. ``field``
    restricts matching to ``tags`` or ``genre``; ``root`` restricts to one
    library root. Returns ``{"total": n, "books": [...]}`` where each book
    lists its display tags per field.
    """
    keys = [tag_key(tag) for tag in tags if tag_key(tag)]
    if not keys:
        raise ValueError("Give at least one tag to search for")
    if match not in MATCH_MODES:
        raise ValueError(f"match must be one of {MATCH_MODES}")
    if field is not None and field not in TAG_FIELDS:
        raise ValueError(f"field must be one of {TAG_FIELDS}")
    if not 1 <= limit <= 1000 or offset < 0:
        raise ValueError("limit must be 1-1000 and offset non-negative")
    clauses = []
    params: list = []
    for key in keys:
        if match == "contains":
            clause = "EXISTS (SELECT 1 FROM book_tags t WHERE t.book_id=b.id AND t.tag_key LIKE ? ESCAPE '\\'"
            params.append("%" + _like_escape(key) + "%")
        else:
            clause = "EXISTS (SELECT 1 FROM book_tags t WHERE t.book_id=b.id AND t.tag_key=?"
            params.append(key)
        if field:
            clause += " AND t.field=?"
            params.append(field)
        clauses.append(clause + ")")
    where = " AND ".join(clauses)
    if root:
        where += " AND b.root=?"
        params.append(root)
    db = connect(database, readonly=True)
    try:
        total = db.execute(f"SELECT COUNT(*) FROM books b WHERE {where}", params).fetchone()[0]
        rows = db.execute(
            f"""SELECT b.id, b.path, b.root, b.title, b.series, b.file_size, b.modified_time_ns, b.page_count,
                       b.tags, b.genre, b.status
                FROM books b WHERE {where} ORDER BY b.path LIMIT ? OFFSET ?""",
            [*params, limit, offset],
        ).fetchall()
    finally:
        db.close()
    books = [
        {**dict(row), "tag_list": split_tags(row["tags"]), "genre_list": split_tags(row["genre"])}
        for row in rows
    ]
    return {"total": total, "books": books}


def tag_counts(database: str | Path, prefix: str = "", *, limit: int = 50) -> list[dict]:
    """Most common tags whose key starts with ``prefix`` (for suggestions)."""
    db = connect(database, readonly=True)
    try:
        rows = db.execute(
            """SELECT tag_key, MIN(tag) AS tag, COUNT(DISTINCT book_id) AS books
               FROM book_tags WHERE tag_key LIKE ? ESCAPE '\\'
               GROUP BY tag_key ORDER BY books DESC, tag_key LIMIT ?""",
            (_like_escape(tag_key(prefix)) + "%", limit),
        ).fetchall()
    finally:
        db.close()
    return [dict(row) for row in rows]


def _like_escape(text: str) -> str:
    """Escape LIKE wildcards so user text matches literally (ESCAPE '\\')."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def index_status(database: str | Path) -> dict:
    """How fresh the index is: book count, indexed roots and the last finished scan.

    ``roots`` lists every root that has books in the index. It isn't the last
    scan's roots: an update of one root keeps the others' books.
    Raises ``FileNotFoundError`` when no index has been built at this path.
    """
    db = connect(database, readonly=True)
    try:
        books = db.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        roots = [row[0] for row in db.execute("SELECT DISTINCT root FROM books ORDER BY root")]
        errors = db.execute("SELECT COUNT(*) FROM books WHERE status='error'").fetchone()[0]
        last = db.execute(
            """SELECT finished_at, roots, seen, added, updated, removed, errors, unstable
               FROM scans WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1"""
        ).fetchone()
    finally:
        db.close()
    return {
        "books": books,
        "unreadable": errors,
        "roots": roots,
        "last_scan": ({**dict(last), "roots": json.loads(last["roots"])} if last else None),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m comic_automation.library.tag_index",
        description="Read-only ComicInfo tag index for library search.",
    )
    parser.add_argument("--database", type=Path, required=True, help="index SQLite file (created if missing)")
    sub = parser.add_subparsers(dest="command", required=True)
    update = sub.add_parser("update", help="scan roots and refresh changed books (reads library files only)")
    update.add_argument("--root", type=Path, action="append", required=True)
    update.add_argument("--exclude-dir", action="append", default=[], help="extra directory name to skip")
    found = sub.add_parser("search", help="books carrying every given tag")
    found.add_argument("--tag", action="append", required=True)
    found.add_argument("--field", choices=TAG_FIELDS)
    found.add_argument("--match", choices=MATCH_MODES, default="exact")
    found.add_argument("--root")
    found.add_argument("--limit", type=int, default=200)
    found.add_argument("--offset", type=int, default=0)
    counts = sub.add_parser("tags", help="most common tags, optionally by prefix")
    counts.add_argument("--prefix", default="")
    counts.add_argument("--limit", type=int, default=50)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "update":
        def progress(summary: UpdateSummary) -> None:
            print(f"seen {summary.seen}, added {summary.added}, updated {summary.updated}", file=sys.stderr, flush=True)
        summary = update_index(args.database, args.root, excluded_directories=args.exclude_dir, progress=progress)
        print(json.dumps(summary.as_dict(), ensure_ascii=False))
    elif args.command == "search":
        print(json.dumps(search(args.database, args.tag, field=args.field, root=args.root,
                                match=args.match, limit=args.limit, offset=args.offset), ensure_ascii=False))
    else:
        print(json.dumps(tag_counts(args.database, args.prefix, limit=args.limit), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
