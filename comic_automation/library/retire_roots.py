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

Without ``--confirm`` the report is one WAL-aware read (`read_consistent_snapshot`:
read-only, one deferred transaction, ``data_version`` before and after), so
a commit landing mid-report refuses it instead of mixing two states. It
prints each root's count and one digest over every candidate location.
``--confirm`` needs one ``--expected ROOT=COUNT`` per root plus that
``--plan-digest``. The candidates are taken again under the write lock,
and a different count or digest refuses with nothing changed: the same
count with different rows is still a different plan. All roots are
retired in one transaction.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Sequence

from comic_automation.database.connection import database_connection
from comic_automation.database.read_guards import DatabaseChangedError, quick_check, read_consistent_snapshot
from comic_automation.library.discovery import normalize_library_path
from comic_automation.library.exclusions import normalize_excluded_directories, path_contains_excluded_directory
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


def candidates(connection: sqlite3.Connection, root: str | Path) -> list[tuple[int, str]]:
    """The current locations ``mark_missing(root, set())`` would retire, as (id, path).

    Same eligibility as mark_missing, built-in exclusions included: a
    location under ``.stversions`` is skipped there, so counting it here
    made the reviewed count unappliable (connector P2 on 1682d52).
    """
    library_root = normalize_library_path(root)
    exclusions = normalize_excluded_directories(None)
    found = []
    for location_id, path in connection.execute(
        "SELECT id, path FROM file_locations WHERE is_current = 1 ORDER BY id"
    ):
        location = normalize_library_path(path)
        try:
            location.relative_to(library_root)
        except ValueError:
            continue
        if path_contains_excluded_directory(location, library_root, excluded_directories=exclusions):
            continue
        found.append((location_id, path))
    return found


def plan_digest(plan: dict[str, list[tuple[int, str]]]) -> str:
    """sha256 over every root's candidate rows, keyed by the normalized root."""
    body = json.dumps({_key(root): rows for root, rows in sorted(plan.items(), key=lambda i: _key(i[0]))},
                      sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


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
    parser.add_argument(
        "--plan-digest", metavar="SHA256",
        help="with --confirm, the digest the read-only report printed",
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
        try:
            plan = read_consistent_snapshot(
                args.database, lambda connection: {root: candidates(connection, root) for root in roots},
                # This module's quick_check binding, so a test can commit
                # from another connection inside the guarded window.
                context="retirement report", integrity_check=quick_check).result
        except DatabaseChangedError as error:
            print(f"REFUSING: {error}. Run the report again.")
            return 1
        digest = plan_digest(plan)
        for root, rows in plan.items():
            print(f"{root}: {len(rows):,} current location(s) to retire")
        print(f"Plan digest: {digest}")
        print("Read-only report. To apply, rerun with --confirm "
              + " ".join(f'--expected "{root}={len(rows)}"' for root, rows in plan.items())
              + f" --plan-digest {digest}")
        return 0

    try:
        expected = _parse_expected(args.expected)
    except ValueError as error:
        print(f"REFUSING: {error}")
        return 1
    if set(expected) != set(keys):
        print("REFUSING: --confirm needs exactly one --expected ROOT=COUNT per --root.")
        return 1
    if not args.plan_digest:
        print("REFUSING: --confirm needs the --plan-digest from the read-only report.")
        return 1

    with database_connection(args.database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            # Taken again under the write lock: what's retired is exactly
            # what was reviewed, or nothing.
            plan = {}
            for root in roots:
                reason = why_not_gone(root)
                if reason:
                    raise _Refused(f"{root}: {reason}")
                plan[root] = candidates(connection, root)
                if len(plan[root]) != expected[_key(root)]:
                    raise _Refused(
                        f"{root} has {len(plan[root])} current location(s) now, "
                        f"expected {expected[_key(root)]}"
                    )
            if plan_digest(plan) != args.plan_digest:
                raise _Refused("the candidate locations differ from the reviewed report")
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
