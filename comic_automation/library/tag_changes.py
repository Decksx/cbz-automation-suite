"""Stage tag edits in a pending list, then push them all with one rewrite per book.

``stage``
    Instant, and nothing in the library changes. It records one change (add,
    remove or rename a tag, in Tags or Genre) and the books it applies to: the
    books a tag search finds in the tag index now, or a given list of paths.

``push``
    Gathers every pending change, book by book in the order they were staged,
    and works out each book's final Tags and Genre from its ComicInfo.xml as it
    is now. Then it writes one :mod:`comic_automation.library.tag_edit` plan
    and applies it, so each book is rewritten once however many changes it
    has, with the same checks, journal and undo. ``--dry-run`` reports what
    would change and writes nothing.

    Changes are applied to each book's current tags, not the ones it had when
    the change was staged. A push that stops partway resumes its own plan on
    the next push. The plan is written whole before any book changes, so a
    push that stopped before it was published (no plan, no journal) touched
    nothing, and its changes simply go back in the queue. If the plan went
    missing after books were rewritten, the push is closed as needing
    attention and its changes are not applied again: some runs of changes
    aren't safe to repeat (remove B, then rename A to B, turns an intended B
    into nothing), and without the plan there's no telling which books it
    reached. A book the push skips (it changed between planning and its
    rewrite, or its ComicInfo.xml can't be edited) is reported in the push's
    summary and not retried: stage it again.

``undo``
    Puts back the original ComicInfo.xml of every book one push edited. If a
    book has changed since, it's left alone and the push stays pushed, with
    the undo's result saved as needing attention; another undo retries it.

Staged changes live in their own SQLite file (``tag_changes.sqlite3``, next
to the tag index), so rebuilding or deleting the index never loses them.
Searches run against the index as it is when the change is staged: a change
staged after another one doesn't see books the first will retag.

Stop the watcher and Camelia before a push or undo: they rewrite books too.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from comic_automation.database import dal
from comic_automation.library import tag_edit, tag_index
from comic_automation.library.tag_bulk import Refused, journal_path

CHANGES_NAME = "tag_changes.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS changes (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    operation TEXT NOT NULL CHECK (operation IN ('add', 'remove', 'rename')),
    field TEXT NOT NULL CHECK (field IN ('tags', 'genre')),
    tag TEXT NOT NULL,
    new_tag TEXT,
    search TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'pushed', 'cancelled', 'undone', 'attention'))
);
CREATE TABLE IF NOT EXISTS pushes (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    plan TEXT NOT NULL,
    summary TEXT,
    undone_at TEXT
);
CREATE TABLE IF NOT EXISTS change_books (
    change_id INTEGER NOT NULL REFERENCES changes(id),
    path TEXT NOT NULL COLLATE NOCASE,
    root TEXT NOT NULL,
    push_id INTEGER REFERENCES pushes(id),
    result TEXT,
    PRIMARY KEY (change_id, path)
);
CREATE INDEX IF NOT EXISTS change_books_push ON change_books(push_id);
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(database: str | Path, *, readonly: bool = False):
    db = dal.open_connection(database, readonly=readonly)
    if not readonly:
        db.executescript(SCHEMA)
    return db


# -------------------------------------------------------------------- stage
def _index_books(index: Path, paths: list[str]) -> list[dict]:
    db = tag_index.connect(index, readonly=True)
    try:
        books = []
        for path in paths:
            row = db.execute("SELECT path, root FROM books WHERE path=? COLLATE NOCASE", (str(path),)).fetchone()
            if row is None:
                raise ValueError(f"{path} isn't in the tag index")
            books.append({"path": row["path"], "root": row["root"]})
        return books
    finally:
        db.close()


def stage(
    changes: str | Path,
    index: str | Path,
    *,
    operation: str,
    tag: str,
    new_tag: str | None = None,
    field: str = "tags",
    search_tags: list[str] | None = None,
    match: str = "exact",
    search_field: str | None = None,
    root: str | None = None,
    paths: list[str] | None = None,
) -> dict:
    """Record one change for the books a search finds (or ``paths``). Changes no book."""
    if operation not in tag_edit.OPERATIONS:
        raise ValueError(f"operation must be one of {tag_edit.OPERATIONS}")
    if field not in tag_edit.ELEMENTS:
        raise ValueError(f"field must be one of {tuple(tag_edit.ELEMENTS)}")
    tag = tag_edit.clean_tag(tag)
    if operation == "rename":
        new_tag = tag_edit.clean_tag(new_tag or "")
    elif new_tag is not None:
        raise ValueError("only a rename takes a new tag")
    index = Path(index)
    if paths:
        books = _index_books(index, paths)
        search = {"paths": len(books)}
    else:
        if not search_tags:
            if operation == "add":
                raise ValueError("an add needs a search to choose the books")
            search_tags, search_field, match = [tag], field, "exact"
        search = {"tags": list(search_tags), "match": match, "field": search_field, "root": root}
        books = list(tag_edit._matches(index, search_tags, match, search_field, root))
    if not books:
        raise ValueError("no books match, so there's nothing to stage")
    db = connect(changes)
    try:
        with dal.transaction(db):
            change_id = db.execute(
                "INSERT INTO changes(created_at, operation, field, tag, new_tag, search) VALUES (?,?,?,?,?,?)",
                (_utc_now(), operation, field, tag, new_tag, json.dumps(search, ensure_ascii=False)),
            ).lastrowid
            db.executemany(
                "INSERT OR IGNORE INTO change_books(change_id, path, root) VALUES (?,?,?)",
                [(change_id, book["path"], book["root"]) for book in books],
            )
            count = db.execute("SELECT COUNT(*) FROM change_books WHERE change_id=?", (change_id,)).fetchone()[0]
    finally:
        db.close()
    return {"id": change_id, "books": count}


def describe(change: dict) -> str:
    """A change in words, e.g. 'Rename "bigeyes" to "Big Eyes" in Tags'."""
    where = tag_edit.ELEMENTS[change["field"]]
    if change["operation"] == "rename":
        return f'Rename "{change["tag"]}" to "{change["new_tag"]}" in {where}'
    return f'{change["operation"].capitalize()} "{change["tag"]}" {"to" if change["operation"] == "add" else "from"} {where}'


def pending(changes: str | Path) -> list[dict]:
    """Every pending change, oldest first, with its book count."""
    if not Path(changes).exists():
        return []
    db = connect(changes, readonly=True)
    try:
        rows = db.execute(
            """SELECT c.*, COUNT(b.path) AS books, COUNT(b.push_id) AS in_push
               FROM changes c LEFT JOIN change_books b ON b.change_id = c.id
               WHERE c.status = 'pending' GROUP BY c.id ORDER BY c.id"""
        ).fetchall()
    finally:
        db.close()
    result = []
    for row in rows:
        change = {key: row[key] for key in ("id", "created_at", "operation", "field", "tag", "new_tag", "books")}
        change["search"] = json.loads(row["search"])
        change["pushing"] = bool(row["in_push"])
        change["description"] = describe(change)
        result.append(change)
    return result


def cancel(changes: str | Path, change_id: int) -> None:
    """Drop one pending change. A change a push has started on can't be cancelled."""
    db = connect(changes)
    try:
        with dal.transaction(db):
            row = db.execute("SELECT status FROM changes WHERE id=?", (change_id,)).fetchone()
            if row is None or row["status"] != "pending":
                raise Refused(f"change {change_id} isn't pending")
            if db.execute("SELECT 1 FROM change_books WHERE change_id=? AND push_id IS NOT NULL",
                          (change_id,)).fetchone():
                raise Refused(f"a push has started on change {change_id}; let it finish")
            db.execute("UPDATE changes SET status='cancelled' WHERE id=?", (change_id,))
    finally:
        db.close()


# --------------------------------------------------------------------- push
def _gather(db) -> list[dict]:
    """Pending books with their changes in staging order, one item per book."""
    rows = db.execute(
        """SELECT b.path, b.root, c.id, c.operation, c.field, c.tag, c.new_tag
           FROM change_books b JOIN changes c ON c.id = b.change_id
           WHERE c.status = 'pending' AND b.push_id IS NULL ORDER BY c.id, b.path"""
    ).fetchall()
    books: dict[str, dict] = {}
    for row in rows:
        book = books.setdefault(row["path"].casefold(), {"path": row["path"], "root": row["root"], "ops": []})
        book["ops"].append({"change_id": row["id"], "operation": row["operation"], "field": row["field"],
                            "tag": row["tag"], "new_tag": row["new_tag"]})
    return list(books.values())


def build_push_plan(index: Path, books: list[dict]) -> dict:
    entries, skipped, per_root = [], [], Counter()
    for book in books:
        entry, reason = tag_edit.plan_book(Path(book["path"]), book["root"], book["ops"])
        change_ids = sorted({op["change_id"] for op in book["ops"]})
        if entry is None:
            skipped.append({"source": book["path"], "reason": reason, "change_ids": change_ids})
            continue
        entry["change_ids"] = change_ids
        entries.append(entry)
        per_root[book["root"]] += 1
    plan = {
        "contract": tag_edit.PLAN_CONTRACT,
        "created_at": _utc_now(),
        "index": str(index),
        "operation": "push",
        "tag": None,
        "new_tag": None,
        "field": None,
        "changes": sorted({op["change_id"] for book in books for op in book["ops"]}),
        "entries": entries,
        "skipped": skipped,
        "bytes": sum(entry["size"] for entry in entries),
        "backup_notes": tag_edit.backup_notes(index, per_root),
    }
    plan["digest"] = tag_edit.plan_digest(plan)
    return plan


NO_CHANGE = "already as asked"
PLAN_MISSING = ("its plan file {plan} is missing, so its changes weren't applied again. Books it reached before "
                "it stopped may already have them: check those books, then stage the changes again")


def _left_out(plan: dict) -> Counter:
    """Why the plan left books out, not counting books that need no change."""
    return Counter(item["reason"] for item in plan["skipped"] if item["reason"] != NO_CHANGE)


def _outline(plan: dict) -> dict:
    return {
        "books": len(plan["entries"]),
        "bytes": plan["bytes"],
        "changes": len(plan["changes"]),
        "unchanged": sum(item["reason"] == NO_CHANGE for item in plan["skipped"]),
        "skipped": dict(_left_out(plan)),
        "backup_notes": plan["backup_notes"],
    }


def _finish(db, push_id: int, plan_path: Path, plan: dict, applied: dict) -> dict:
    """Record each book's result, close the push, and mark its changes pushed."""
    records = tag_edit.Journal(journal_path(plan_path)).records()
    edited = {r["index"] for r in records if r["step"] == "edited"}
    # A book skipped once and edited when the push resumed counts as edited only.
    reasons = {r["index"]: r["reason"] for r in records if r["step"] == "skipped" and r["index"] not in edited}
    results = []
    for i, entry in enumerate(plan["entries"]):
        result = "edited" if i in edited else f"skipped: {reasons.get(i, 'not reached')}"
        results += [(result, push_id, cid, entry["source"]) for cid in entry["change_ids"]]
    for item in plan["skipped"]:
        result = "no change" if item["reason"] == NO_CHANGE else f"skipped: {item['reason']}"
        results += [(result, push_id, cid, item["source"]) for cid in item["change_ids"]]
    # One list of reasons: the books the plan left out, then the ones apply skipped.
    skipped = _left_out(plan) + Counter(reasons.values())
    summary = {**_outline(plan), "edited": applied["edited"], "already_done": applied["already_done"],
               "skipped": dict(skipped), "index": applied["index"]}
    with dal.transaction(db):
        db.executemany("UPDATE change_books SET result=? WHERE push_id=? AND change_id=? AND path=?", results)
        db.execute("UPDATE pushes SET finished_at=?, summary=? WHERE id=?",
                   (_utc_now(), json.dumps(summary, ensure_ascii=False), push_id))
        db.execute(
            """UPDATE changes SET status='pushed' WHERE status='pending' AND id IN
               (SELECT change_id FROM change_books WHERE push_id=?)""", (push_id,))
    return {"push": push_id, "plan": str(plan_path), **summary}


def _partial(plan_path: Path) -> Path:
    return plan_path.with_name(plan_path.name + ".partial")


def _plan_missing(db, push_id: int, plan_path: Path) -> dict:
    """Close a push whose plan is gone, without applying its changes again.

    Some runs of changes aren't safe to repeat, and without the plan there's no
    telling which books the push already rewrote, so its changes are marked as
    needing attention instead of going back in the queue.
    """
    message = PLAN_MISSING.format(plan=plan_path)
    with dal.transaction(db):
        db.execute("UPDATE change_books SET result='needs attention: plan missing' WHERE push_id=?", (push_id,))
        db.execute("UPDATE changes SET status='attention' WHERE status='pending' AND id IN "
                   "(SELECT change_id FROM change_books WHERE push_id=?)", (push_id,))
        db.execute("UPDATE pushes SET finished_at=?, summary=? WHERE id=?",
                   (_utc_now(), json.dumps({"attention": message}, ensure_ascii=False), push_id))
    return {"push": push_id, "attention": message}


def push(changes: str | Path, index: str | Path, plans_dir: str | Path, *,
         dry_run: bool = False, progress=None) -> dict:
    """Apply every pending change, rewriting each book once. See the module docstring."""
    # Stored whole, so a resume or undo from another folder finds the plan and journal.
    index, plans_dir = Path(index).resolve(), Path(plans_dir).resolve()
    if not Path(changes).exists():
        return {"books": 0, "message": "nothing is staged"}
    db = connect(changes, readonly=dry_run)
    try:
        open_push = db.execute("SELECT id, plan FROM pushes WHERE finished_at IS NULL ORDER BY id").fetchone()
        if open_push is not None:
            if dry_run:
                return {"books": 0, "message": f"push {open_push['id']} stopped partway; a push resumes it"}
            plan_path = Path(open_push["plan"])
            if not plan_path.exists() and not journal_path(plan_path).exists():
                # Stopped before its plan was published: no book was touched.
                with dal.transaction(db):
                    db.execute("UPDATE change_books SET push_id=NULL WHERE push_id=?", (open_push["id"],))
                    db.execute("UPDATE pushes SET finished_at=?, summary=? WHERE id=?",
                               (_utc_now(), json.dumps({"abandoned": "stopped before its plan was written"}),
                                open_push["id"]))
                _partial(plan_path).unlink(missing_ok=True)
                return push(changes, index, plans_dir, dry_run=dry_run, progress=progress)
            if not plan_path.exists():
                return _plan_missing(db, open_push["id"], plan_path)
            plan = tag_edit.load_plan(plan_path)
            applied = tag_edit.apply_plan(plan_path, expect_digest=plan["digest"],
                                          expect_count=len(plan["entries"]), progress=progress)
            return {"resumed": True, **_finish(db, open_push["id"], plan_path, plan, applied)}
        books = _gather(db)
        if not books:
            return {"books": 0, "message": "nothing is pending"}
        plan = build_push_plan(index, books)
        if dry_run:
            return {"dry_run": True, **_outline(plan)}
        plans_dir.mkdir(parents=True, exist_ok=True)
        with dal.transaction(db):
            push_id = db.execute("INSERT INTO pushes(started_at, plan) VALUES (?, '')", (_utc_now(),)).lastrowid
            plan_path = plans_dir / f"push-{push_id:04d}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.json"
            db.execute("UPDATE pushes SET plan=? WHERE id=?", (str(plan_path), push_id))
            db.executemany(
                "UPDATE change_books SET push_id=? WHERE change_id=? AND path=? AND push_id IS NULL",
                [(push_id, op["change_id"], book["path"]) for book in books for op in book["ops"]],
            )
        # Published whole: a stop before the rename leaves no plan and no journal,
        # which the next push recognises as a push that touched nothing.
        with open(_partial(plan_path), "x", encoding="utf-8") as handle:
            handle.write(json.dumps(plan, indent=1, ensure_ascii=False))
            handle.flush()
            os.fsync(handle.fileno())
        os.rename(_partial(plan_path), plan_path)
        applied = tag_edit.apply_plan(plan_path, expect_digest=plan["digest"],
                                      expect_count=len(plan["entries"]), progress=progress)
        return _finish(db, push_id, plan_path, plan, applied)
    finally:
        db.close()


def undo(changes: str | Path, push_id: int) -> dict:
    """Put back the original ComicInfo.xml of every book one push edited."""
    db = connect(changes)
    try:
        row = db.execute("SELECT plan, finished_at, summary FROM pushes WHERE id=?", (push_id,)).fetchone()
        if row is None:
            raise Refused(f"there's no push {push_id}")
        if row["finished_at"] is None:
            raise Refused(f"push {push_id} stopped partway; run push to finish it first")
        counts = tag_edit.undo_plan(row["plan"])
        with dal.transaction(db):
            if counts["skipped"]:
                # Not undone: the push stays pushed, and another undo retries what was left.
                counts["attention"] = (f"{counts['skipped']} of the books weren't restored because they "
                                       "changed after the push")
                summary = {**json.loads(row["summary"] or "{}"), "undo": counts}
                db.execute("UPDATE pushes SET summary=? WHERE id=?",
                           (json.dumps(summary, ensure_ascii=False), push_id))
            else:
                db.execute("UPDATE pushes SET undone_at=? WHERE id=?", (_utc_now(), push_id))
                db.execute("UPDATE changes SET status='undone' WHERE id IN "
                           "(SELECT change_id FROM change_books WHERE push_id=?)", (push_id,))
    finally:
        db.close()
    return {"push": push_id, **counts}


def history(changes: str | Path, limit: int = 20) -> list[dict]:
    """The latest pushes, newest first."""
    if not Path(changes).exists():
        return []
    db = connect(changes, readonly=True)
    try:
        rows = db.execute("SELECT * FROM pushes ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    finally:
        db.close()
    return [{"id": r["id"], "started_at": r["started_at"], "finished_at": r["finished_at"],
             "undone_at": r["undone_at"], "plan": r["plan"],
             "summary": json.loads(r["summary"]) if r["summary"] else None} for r in rows]


# ---------------------------------------------------------------------- CLI
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m comic_automation.library.tag_changes",
        description="Stage tag changes, then push them with one rewrite per book.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p, index=True):
        p.add_argument("--changes", required=True, help=f"the pending changes file ({CHANGES_NAME})")
        if index:
            p.add_argument("--index", required=True, help="the tag index (tag_index.sqlite3)")

    st = sub.add_parser("stage", help="record one change for the books a search finds (changes no book)")
    common(st)
    st.add_argument("--tag", action="append", default=[], help="search tag choosing the books; repeat for AND")
    st.add_argument("--match", choices=tag_index.MATCH_MODES, default="exact")
    st.add_argument("--search-field", choices=tag_index.TAG_FIELDS)
    st.add_argument("--root", help="only books in this library root")
    change = st.add_mutually_exclusive_group(required=True)
    change.add_argument("--add", metavar="TAG")
    change.add_argument("--remove", metavar="TAG")
    change.add_argument("--rename", nargs=2, metavar=("OLD", "NEW"))
    st.add_argument("--field", choices=tuple(tag_edit.ELEMENTS), default="tags")

    ls = sub.add_parser("list", help="show pending changes and recent pushes")
    common(ls, index=False)

    cn = sub.add_parser("cancel", help="drop one pending change")
    common(cn, index=False)
    cn.add_argument("--id", required=True, type=int)

    pu = sub.add_parser("push", help="apply every pending change (stop the watcher and Camelia first)")
    common(pu)
    pu.add_argument("--plans-dir", required=True, help="where the push's plan and journal are written")
    pu.add_argument("--dry-run", action="store_true", help="report what would change; write nothing")

    un = sub.add_parser("undo", help="put back the original ComicInfo of every book one push edited")
    common(un, index=False)
    un.add_argument("--push", required=True, type=int)
    return parser


def _print(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=1))


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "stage":
            if args.add:
                operation, tag, new_tag = "add", args.add, None
            elif args.remove:
                operation, tag, new_tag = "remove", args.remove, None
            else:
                operation, (tag, new_tag) = "rename", args.rename
            _print(stage(args.changes, args.index, operation=operation, tag=tag, new_tag=new_tag,
                         field=args.field, search_tags=args.tag, match=args.match,
                         search_field=args.search_field, root=args.root))
        elif args.command == "list":
            _print({"pending": pending(args.changes), "pushes": history(args.changes)})
        elif args.command == "cancel":
            cancel(args.changes, args.id)
            _print({"cancelled": args.id})
        elif args.command == "push":
            def progress(done, total):
                if done == total or done % 50 == 0:
                    print(f"edited {done:,} of {total:,} books", flush=True)
            result = push(args.changes, args.index, args.plans_dir, dry_run=args.dry_run, progress=progress)
            _print(result)
            for note in result.get("backup_notes", []):
                print(f"Note: {note}", file=sys.stderr)
        else:
            _print(undo(args.changes, args.push))
    except (Refused, ValueError, FileNotFoundError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
