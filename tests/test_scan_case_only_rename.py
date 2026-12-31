"""A case-only rename keeps the archive's identity.

On a case-insensitive volume, ``Issue ch. 2.cbz`` and ``Issue Ch. 2.cbz``
are one file. ``record_archive`` used to look paths up by exact text, so a
case-only rename minted a second archive, while ``mark_missing`` compared
casefolded keys and kept the old row current too. A 2026-12-30 rehearsal
of the database catch-up left 231 paths tracked twice that way.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from comic_automation.database.connection import database_connection
from comic_automation.database.migrations import apply_migrations
from comic_automation.library import scan_library
from comic_automation.library.changed_scopes import changed_scopes


pytestmark = pytest.mark.skipif(os.name != "nt", reason="needs a case-insensitive volume")

MIGRATIONS = Path(__file__).resolve().parents[1] / "comic_automation" / "database" / "migrations"


def _archive(path: Path, content: bytes = b"same bytes") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _rows(connection):
    archives = connection.execute("SELECT COUNT(*) FROM archive_files").fetchone()[0]
    locations = connection.execute(
        "SELECT archive_id, path, is_current FROM file_locations ORDER BY id"
    ).fetchall()
    return archives, [(r["archive_id"], r["path"], r["is_current"]) for r in locations]


def _last_event(connection):
    return connection.execute(
        "SELECT archive_id, event_type, source_path, destination_path FROM file_events ORDER BY id DESC LIMIT 1"
    ).fetchone()


@pytest.fixture
def db(tmp_path):
    with database_connection(tmp_path / "inventory.db") as connection:
        apply_migrations(connection, MIGRATIONS)
        yield connection


def test_a_case_only_file_rename_keeps_one_identity(tmp_path, db):
    library = tmp_path / "library"
    old = _archive(library / "Series" / "Issue ch. 2.cbz")
    scan_library(db, library)
    jobs_before = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    old_text = str(old.resolve())  # before the rename: resolve() returns the case on disk
    new = old.with_name("Issue Ch. 2.cbz")
    os.rename(old, new)

    summary = scan_library(db, library)

    archives, locations = _rows(db)
    assert archives == 1
    assert locations == [(1, str(new.resolve()), 1)]
    assert (summary.new, summary.unchanged, summary.missing) == (0, 1, 0)
    # Same bytes, so nothing needs re-inspecting.
    assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == jobs_before
    event = _last_event(db)
    assert (event["archive_id"], event["event_type"]) == (1, "renamed")
    assert event["source_path"] == old_text
    assert event["destination_path"] == str(new.resolve())


def test_a_case_only_folder_rename_keeps_one_identity(tmp_path, db):
    library = tmp_path / "library"
    _archive(library / "ASUKA DNA MERGE" / "ASUKA DNA MERGE.cbz")
    scan_library(db, library)
    os.rename(library / "ASUKA DNA MERGE", library / "Asuka DNA Merge")

    scan_library(db, library)

    archives, locations = _rows(db)
    assert archives == 1
    assert [p for _, p, current in locations if current] == [
        str((library / "Asuka DNA Merge" / "ASUKA DNA MERGE.cbz").resolve())
    ]


def test_a_missing_location_that_returns_in_another_case_is_restored(tmp_path, db):
    library = tmp_path / "library"
    old = _archive(library / "Issue ch. 2.cbz")
    scan_library(db, library)
    old.unlink()
    scan_library(db, library)
    assert _rows(db)[1][0][2] == 0

    _archive(old.with_name("Issue CH. 2.cbz"), b"restored bytes")
    summary = scan_library(db, library)

    archives, locations = _rows(db)
    assert archives == 1
    assert locations == [(1, str(old.with_name("Issue CH. 2.cbz").resolve()), 1)]
    assert summary.changed == 1
    assert _last_event(db)["event_type"] == "restored"


def test_two_existing_spellings_are_never_guessed_between(tmp_path, db):
    # A database that already holds two spellings of one path can't say
    # which identity is right, so the scan keeps its old behaviour (a new
    # archive) instead of silently merging into one of them.
    library = tmp_path / "library"
    real = _archive(library / "Issue.cbz")
    for archive_id, spelling in ((1, "ISSUE.cbz"), (2, "issue.CBZ")):
        db.execute("INSERT INTO archive_files (id, file_size, created_at, updated_at) VALUES (?, 1, 'x', 'x')",
                   (archive_id,))
        db.execute(
            "INSERT INTO file_locations (archive_id, path, is_current, file_size, modified_time_ns,"
            " first_seen_at, last_seen_at) VALUES (?, ?, 1, 1, 1, 'x', 'x')",
            # library.resolve() / spelling, not (library / spelling).resolve():
            # resolve() returns the case on disk, which would merge the two.
            (archive_id, str(library.resolve() / spelling)),
        )
    db.commit()

    summary = scan_library(db, library)

    assert summary.new == 1
    assert db.execute("SELECT COUNT(*) FROM archive_files").fetchone()[0] == 3
    assert real.exists()


def test_the_changed_scope_planner_plans_a_renamed_folder_under_its_new_spelling(tmp_path):
    # Before the identity fix a case-only rename surfaced as "discovered" at
    # the new path. Now it's one "renamed" event whose source_path is the old
    # spelling, so the planner must read destination_path too, or the
    # renamed series drops out of the scoped plan (connector P2 on 719b7aa).
    library, catalog = tmp_path / "library", tmp_path / "catalog.db"
    _archive(library / "SERIES" / "Issue 1.cbz")
    with database_connection(catalog) as connection:
        apply_migrations(connection, MIGRATIONS)
        scan_library(connection, library)
        os.rename(library / "SERIES", library / "Series")
        batch = scan_library(connection, library).batch_id
        assert _last_event(connection)["event_type"] == "renamed"

    chosen = changed_scopes(catalog, library, batch_id=batch, since=False)

    assert chosen.planned == ["Series"]
    assert chosen.events == 1
