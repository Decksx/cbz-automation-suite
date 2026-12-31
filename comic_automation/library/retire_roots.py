"""Retire the locations still current under library roots that are gone.

Step 4 of docs/database_catchup_plan.md. ``mark_missing`` only touches
paths under the root a scan walks, so a folder that was moved or deleted
on purpose (``X:\\Graphic Novels``, ``X:\\_extraneous`` and
``X:\\Horrorsplat`` in December 2026) keeps its locations current
forever. This marks them missing, for an explicit list of roots,
report-first.

A root counts as gone only when its parent folder lists and the root
isn't in it. An offline drive or an unreadable parent refuses instead,
because a root that's merely offline must never be retired.

Without ``--confirm`` the database is opened read-only and the counts are
printed. ``--confirm`` needs one ``--expected ROOT=COUNT`` per root. The
counts are taken again under the write lock, and any difference refuses
with nothing changed. All roots are retired in one transaction.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path
from typing import Sequence

from comic_automation.database.connection import database_connection
from comic_automation.database.dal import connection_scope
from comic_automation.library.discovery import normalize_library_path
from comic_automation.library.repository import LibraryRepository


def _key(path: str | Path) -> str:
    return str(normalize_library_path(path)).casefold()


def why_not_gone(root: str | Path) -> str | None:
    """The reason *root* can't be retired, or None if it is provably gone."""
    path = normalize_library_path(root)
    parent = path.parent
    if parent == path:
        return f"{path} is a drive root"
    try:
        names = {name.casefold() for name in os.listdir(parent)}
    except OSError as error:
        return (
            f"its parent {parent} can't be listed ({type(error).__name__}), "
            "so the drive may be offline"
        )
    if path.name.casefold() in names:
        return f"{path} still exists"
    return None


def current_under(connection: sqlite3.Connection, root: str | Path) -> int:
    """Current locations under *root*, matched the way mark_missing matches."""
    library_root = normalize_library_path(root)
    count = 0
    for (path,) in connection.execute(
        "SELECT path FROM file_locations WHERE is_current = 1"
    ):
        try:
            normalize_library_path(path).relative_to(library_root)
        except ValueError:
            continue
        count += 1
    return count


def _parse_expected(values: Sequence[str]) -> dict[str, int]:
    expected: dict[str, int] = {}
    for value in values:
        root, separator, count = value.rpartition("=")
        if not separator or not root or not count.isdigit():
            raise ValueError(f"--expected wants ROOT=COUNT, got {value!r}")
        expected[_key(root)] = int(count)
    return expected


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Mark missing the current locations under library roots that "
            "no longer exist. Read-only without --confirm."
        )
    )
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument(
        "--root", action="append", required=True,
        help="a retired root; repeat for each",
    )
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument(
        "--expected", action="append", default=[], metavar="ROOT=COUNT",
        help="with --confirm, the reviewed count for each root",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    roots = list(args.root)

    keys = [_key(root) for root in roots]
    if len(set(keys)) != len(keys):
        print("REFUSING: the same root is listed twice.")
        return 1
    # A root nested in another is refused below: its parent is inside a
    # root that's gone, so it can't be listed.

    refusals = [(root, why_not_gone(root)) for root in roots]
    refusals = [(root, reason) for root, reason in refusals if reason]
    if refusals:
        for root, reason in refusals:
            print(f"REFUSING {root}: {reason}")
        return 1

    if not args.confirm:
        with connection_scope(args.database, readonly=True) as connection:
            counts = {root: current_under(connection, root) for root in roots}
        for root, count in counts.items():
            print(f"{root}: {count:,} current location(s) to retire")
        print("Read-only report. To apply, rerun with --confirm "
              + " ".join(f'--expected "{root}={count}"' for root, count in counts.items()))
        return 0

    try:
        expected = _parse_expected(args.expected)
    except ValueError as error:
        print(f"REFUSING: {error}")
        return 1
    if set(expected) != set(keys):
        print("REFUSING: --confirm needs exactly one --expected ROOT=COUNT per --root.")
        return 1

    with database_connection(args.database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            # Taken again under the write lock: what's retired is exactly
            # what was reviewed, or nothing.
            for root in roots:
                reason = why_not_gone(root)
                if reason:
                    raise _Refused(f"{root}: {reason}")
                count = current_under(connection, root)
                if count != expected[_key(root)]:
                    raise _Refused(
                        f"{root} has {count} current location(s) now, "
                        f"expected {expected[_key(root)]}"
                    )
            repository = LibraryRepository(connection)
            retired = {}
            for root in roots:
                retired[root] = repository.mark_missing(root, set())
                if retired[root] != expected[_key(root)]:
                    raise RuntimeError(
                        f"{root}: marked {retired[root]}, expected {expected[_key(root)]}"
                    )
            connection.execute("COMMIT")
        except _Refused as refusal:
            connection.execute("ROLLBACK")
            print(f"REFUSING: {refusal}. Nothing was changed.")
            return 1
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
    for root, count in retired.items():
        print(f"{root}: retired {count:,}")
    return 0


class _Refused(Exception):
    pass


if __name__ == "__main__":
    sys.exit(main())
