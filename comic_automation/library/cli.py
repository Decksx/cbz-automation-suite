from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Sequence

from comic_automation.database.connection import database_connection
from comic_automation.database.read_guards import DatabaseChangedError, quick_check, read_consistent_snapshot
from comic_automation.database.migrations import apply_migrations
from comic_automation.library.discovery import discover_archives
from comic_automation.library.repository import (
    LibraryRepository,
    _path_key,
    missing_digest,
    scan_library,
)


DEFAULT_MIGRATION_DIRECTORY = (
    Path(__file__).resolve().parents[1]
    / "database"
    / "migrations"
)


def positive_integer(value: str) -> int:
    parsed = int(value)

    if parsed < 1:
        raise argparse.ArgumentTypeError(
            "value must be at least 1"
        )

    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Perform a production-safe read-only comic library audit."
        )
    )

    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)

    parser.add_argument(
        "--batch-size",
        type=positive_integer,
        default=500,
    )
    parser.add_argument(
        "--limit",
        type=positive_integer,
    )
    parser.add_argument(
        "--resume",
        action="store_true",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Enumerate metadata without writing to SQLite. With an "
            "existing database, also report what would be registered "
            "and the digest of the locations that would be marked missing."
        ),
    )
    parser.add_argument(
        "--expected-missing-digest",
        help=(
            "The missing digest a --dry-run of this root reported. The "
            "scan then marks missing only that exact set, or none."
        ),
    )
    parser.add_argument(
        "--progress-every",
        type=positive_integer,
        default=1000,
    )
    parser.add_argument(
        "--json-output",
        type=Path,
    )
    parser.add_argument(
        "--minimum-free-space-gb",
        type=float,
        default=5.0,
    )
    parser.add_argument(
        "--exclude-directory",
        action="append",
        default=[],
        help=(
            "Directory name to exclude. May be supplied multiple "
            "times. Common system and Syncthing directories are "
            "excluded automatically."
        ),
    )

    return parser


def preflight(
    root: Path,
    database: Path,
    *,
    minimum_free_space_gb: float,
    dry_run: bool,
) -> None:
    resolved_root = root.resolve(strict=False)

    if not resolved_root.exists():
        raise FileNotFoundError(
            f"Library root does not exist: {resolved_root}"
        )

    if not resolved_root.is_dir():
        raise NotADirectoryError(
            f"Library root is not a directory: {resolved_root}"
        )

    if minimum_free_space_gb < 0:
        raise ValueError(
            "minimum_free_space_gb cannot be negative."
        )

    if dry_run:
        return

    database_parent = database.resolve(
        strict=False
    ).parent
    database_parent.mkdir(parents=True, exist_ok=True)

    usage = shutil.disk_usage(database_parent)
    free_gb = usage.free / (1024 ** 3)

    if free_gb < minimum_free_space_gb:
        raise RuntimeError(
            f"Database volume has only {free_gb:.2f} GB free; "
            f"{minimum_free_space_gb:.2f} GB is required."
        )


def write_json_output(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def run_dry_scan(
    root: Path,
    *,
    limit: int | None,
    progress_every: int,
    excluded_directories: list[str] | None = None,
    database: Path | None = None,
) -> dict:
    started = time.monotonic()
    seen_path_keys: set[str] = set()
    seen_paths: list[str] = []
    scanned = 0
    errors = 0
    excluded_directory_count = 0
    limited = False

    def on_error(path: Path, error: OSError) -> None:
        nonlocal errors
        errors += 1
        print(
            f"Warning: unable to inspect {path}: {error}",
            file=sys.stderr,
        )

    def on_excluded_directory(path: Path) -> None:
        nonlocal excluded_directory_count
        excluded_directory_count += 1

    for archive in discover_archives(
        root,
        excluded_directories=excluded_directories,
        on_error=on_error,
        on_excluded_directory=on_excluded_directory,
    ):
        if limit is not None and scanned >= limit:
            limited = True
            break

        scanned += 1
        seen_paths.append(str(archive.path))
        seen_path_keys.add(_path_key(archive.path))

        if scanned % progress_every == 0:
            print(
                f"Progress: {scanned:,} files; "
                f"current={archive.path}"
            )

    new = 0
    missing = 0
    planned_digest = None
    missing_skipped = None
    if database is not None and database.is_file():
        # The plan a reviewer approves, computed the same way the live
        # scan computes it, in one WAL-aware read (read-only, one deferred
        # transaction, data_version before and after). Otherwise a commit
        # between the "known" query and plan_missing could pair counts from
        # two states and still issue a digest (connector P1 on 90764c2).
        def read(connection):
            repository = LibraryRepository(connection)
            exact, keys = set(), set()
            for (path,) in connection.execute("SELECT path FROM file_locations"):
                exact.add(path)
                keys.add(_path_key(path))
            # New the way record_archive decides it: an untracked exact path
            # is new unless it's a case-only rename of one tracked spelling.
            # Only paths whose folded key is tracked need that lookup, which
            # keeps the per-path query off the common case.
            new = sum(
                1 for path in seen_paths
                if path not in exact
                and (_path_key(path) not in keys or not repository.reuses_location(path))
            )
            return new, repository.plan_missing(
                root,
                seen_path_keys,
                excluded_directories=excluded_directories,
            )

        try:
            new, planned = read_consistent_snapshot(
                database, read, context="dry-run plan", integrity_check=quick_check).result
        except DatabaseChangedError as error:
            # No digest means the real run can't apply missing marks from it.
            print(f"Warning: {error}; no missing digest issued, run the dry run again.", file=sys.stderr)
            planned, missing_skipped = [], "database_changed"
        missing = len(planned)
        if missing_skipped is None:
            if limited:
                missing_skipped = "limited"
            elif errors:
                missing_skipped = "errors"
            else:
                planned_digest = missing_digest(planned)

    return {
        "batch_id": None,
        "scanned": scanned,
        "new": new,
        "changed": 0,
        "unchanged": 0,
        "missing": missing,
        "jobs_queued": 0,
        "errors": errors,
        "excluded_directories": excluded_directory_count,
        "resumed": False,
        "limited": limited,
        "dry_run": True,
        "elapsed_seconds": time.monotonic() - started,
        "missing_digest": planned_digest,
        "missing_skipped": missing_skipped,
    }


def run_discovery(
    *,
    root: Path,
    database: Path,
    batch_size: int,
    limit: int | None = None,
    resume: bool = False,
    dry_run: bool = False,
    progress_every: int = 1000,
    json_output: Path | None = None,
    minimum_free_space_gb: float = 5.0,
    excluded_directories: list[str] | None = None,
    migration_directory: Path = DEFAULT_MIGRATION_DIRECTORY,
    expected_missing_digest: str | None = None,
) -> int:
    preflight(
        root,
        database,
        minimum_free_space_gb=minimum_free_space_gb,
        dry_run=dry_run,
    )

    if dry_run:
        output = run_dry_scan(
            root,
            limit=limit,
            progress_every=progress_every,
            excluded_directories=excluded_directories,
            database=database,
        )
    else:
        def progress(scanned: int, path: Path) -> None:
            if scanned % progress_every == 0:
                print(
                    f"Progress: {scanned:,} files; current={path}"
                )

        with database_connection(database) as connection:
            applied = apply_migrations(
                connection,
                migration_directory,
            )

            summary = scan_library(
                connection,
                root,
                batch_size=batch_size,
                excluded_directories=excluded_directories,
                limit=limit,
                resume=resume,
                progress_callback=progress,
                expected_missing_digest=expected_missing_digest,
            )

        output = {
            **summary.__dict__,
            "migrations": applied,
        }

    output["root"] = str(root.resolve(strict=False))
    output["database"] = str(
        database.resolve(strict=False)
    )

    print("Read-only library discovery completed.")
    print(f"Root:        {output['root']}")
    print(f"Database:    {output['database']}")
    print(f"Batch ID:    {output.get('batch_id')}")
    print(f"Scanned:     {output['scanned']}")
    print(f"New:         {output['new']}")
    print(f"Changed:     {output['changed']}")
    print(f"Unchanged:   {output['unchanged']}")
    print(f"Missing:     {output['missing']}")
    print(f"Jobs queued: {output['jobs_queued']}")
    print(f"Errors:      {output['errors']}")
    print(
        "Excluded:    "
        f"{output.get('excluded_directories', 0)} directories"
    )
    print(f"Resumed:     {output['resumed']}")
    print(f"Limited:     {output['limited']}")
    print(f"Dry run:     {output.get('dry_run', False)}")
    if output.get("missing_digest"):
        print(f"Missing digest: {output['missing_digest']}")
    if output.get("missing_skipped"):
        print(f"Missing marks skipped: {output['missing_skipped']}")
    if dry_run and output.get("missing_digest"):
        print(
            "To mark exactly these missing, rerun without --dry-run and "
            f"with --expected-missing-digest {output['missing_digest']}"
        )
    print(
        f"Elapsed:     {output['elapsed_seconds']:.2f} seconds"
    )

    if json_output is not None:
        write_json_output(json_output, output)
        print(
            f"JSON output: {json_output.resolve(strict=False)}"
        )

    # A reviewed set that couldn't be applied is a failure for a runbook.
    if expected_missing_digest is not None and output.get("missing_skipped"):
        return 2
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        return run_discovery(
            root=args.root,
            database=args.database,
            batch_size=args.batch_size,
            limit=args.limit,
            resume=args.resume,
            dry_run=args.dry_run,
            progress_every=args.progress_every,
            json_output=args.json_output,
            minimum_free_space_gb=(
                args.minimum_free_space_gb
            ),
            excluded_directories=args.exclude_directory,
            expected_missing_digest=args.expected_missing_digest,
        )
    except Exception as exc:
        print(
            f"Library discovery failed: {exc}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
