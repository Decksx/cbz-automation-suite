"""The repair command's dry run never writes to the database.

Before, every run opened the database with the writable connection, which
creates a missing file and sets WAL mode, so even a plan changed the file
beside a live database (docs/database_catchup_plan.md, code item b).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from comic_automation.database.connection import database_connection
from comic_automation.database.migrations import apply_migrations
from comic_automation.library.relocation_repair import main


MIGRATIONS = Path(__file__).resolve().parents[1] / "comic_automation" / "database" / "migrations"


def _journal_mode(path: Path) -> str:
    connection = sqlite3.connect(path)
    try:
        return connection.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        connection.close()


@pytest.fixture()
def moved(tmp_path: Path):
    """A database in rollback-journal mode with one archive whose file moved."""
    database = tmp_path / "test.db"
    with database_connection(database) as connection:
        apply_migrations(connection, MIGRATIONS)
        payload = b"the same bytes"
        digest = hashlib.sha256(payload).hexdigest()
        original = tmp_path / "library" / "old" / "Issue.cbz"
        archive_id = connection.execute("INSERT INTO archive_files (file_size) VALUES (?)", (len(payload),)).lastrowid
        connection.execute(
            "INSERT INTO file_locations (archive_id, path, is_current, file_size, modified_time_ns)"
            " VALUES (?, ?, 1, ?, 1)", (archive_id, str(original), len(payload)))
        connection.execute(
            "INSERT INTO archive_hashes (archive_id, algorithm, algorithm_version, digest, file_size,"
            " modified_time_ns, bytes_read) VALUES (?, 'sha256', '1', ?, ?, 1, ?)",
            (archive_id, digest, len(payload), len(payload)))
        # A page signature that agrees with the hash row, as the planner requires.
        connection.execute(
            "INSERT INTO archive_content_signatures (archive_id, algorithm, algorithm_version, digest,"
            " page_count, image_bytes, source_file_size, source_modified_time_ns)"
            " VALUES (?, 'ordered-page-sha256', '1', 'sig', 10, 1024, ?, 1)", (archive_id, len(payload)))
    sqlite3.connect(database).execute("PRAGMA journal_mode = DELETE").fetchone()
    target = tmp_path / "library" / "new" / "Issue.cbz"
    target.parent.mkdir(parents=True)
    target.write_bytes(payload)
    return database, tmp_path / "library", target


def test_a_dry_run_leaves_the_journal_mode_and_rows_alone(moved, tmp_path):
    database, root, _ = moved
    before = database.read_bytes()

    assert main(["--database", str(database), "--root", str(root),
                 "--json-output", str(tmp_path / "plan.json")]) == 0

    assert json.loads((tmp_path / "plan.json").read_text())["repairs"]
    assert _journal_mode(database) == "delete"
    assert database.read_bytes() == before


def test_a_dry_run_never_creates_a_missing_database(tmp_path):
    missing = tmp_path / "nowhere" / "missing.db"

    with pytest.raises(FileNotFoundError):
        main(["--database", str(missing)])

    assert not missing.exists()
    assert not missing.parent.exists()


def test_confirm_still_applies_the_reviewed_plan(moved, tmp_path):
    database, root, target = moved
    plan_json = tmp_path / "plan.json"
    main(["--database", str(database), "--root", str(root), "--json-output", str(plan_json)])
    plan = json.loads(plan_json.read_text())

    assert main(["--database", str(database), "--root", str(root), "--confirm",
                 "--expected-count", str(len(plan["repairs"])), "--plan-digest", plan["plan_digest"]]) == 0

    with database_connection(database) as connection:
        current = [r[0] for r in connection.execute("SELECT path FROM file_locations WHERE is_current = 1")]
    assert current == [str(target)]
