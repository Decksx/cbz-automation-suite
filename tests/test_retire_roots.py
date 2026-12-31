"""Retiring the locations under library roots that are gone (plan step 4)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from comic_automation.database.connection import database_connection
from comic_automation.database.migrations import apply_migrations
from comic_automation.library.retire_roots import main


MIGRATIONS = Path(__file__).resolve().parents[1] / "comic_automation" / "database" / "migrations"


@pytest.fixture()
def library(tmp_path: Path):
    """X:\\ stand-in: Comix still exists; Old and Old 2 are gone from disk."""
    drive = tmp_path / "drive"
    (drive / "Comix").mkdir(parents=True)
    database = tmp_path / "test.db"
    paths = [
        drive / "Old" / "A" / "1.cbz",
        drive / "Old" / "B.cbz",
        drive / "Old 2" / "C.cbz",  # a sibling that only shares a prefix
        drive / "Comix" / "D.cbz",
    ]
    with database_connection(database) as connection:
        apply_migrations(connection, MIGRATIONS)
        for path in paths:
            archive_id = connection.execute("INSERT INTO archive_files (file_size) VALUES (1)").lastrowid
            connection.execute(
                "INSERT INTO file_locations (archive_id, path, is_current, file_size, modified_time_ns)"
                " VALUES (?, ?, 1, 1, 1)", (archive_id, str(path)))
    # Rollback-journal mode, so a writable open (which sets WAL) shows up.
    sqlite3.connect(database).execute("PRAGMA journal_mode = DELETE").fetchone()
    return database, drive


def _current(database: Path) -> list[str]:
    with database_connection(database) as connection:
        return sorted(Path(r[0]).name for r in connection.execute(
            "SELECT path FROM file_locations WHERE is_current = 1"))


def test_the_report_counts_and_changes_nothing(library, capsys):
    database, drive = library
    before = database.read_bytes()

    assert main(["--database", str(database), "--root", str(drive / "Old")]) == 0

    out = capsys.readouterr().out
    assert ": 2 current location(s) to retire" in out
    assert f'--expected "{drive / "Old"}=2"' in out
    assert database.read_bytes() == before


def test_confirm_retires_exactly_the_reviewed_locations(library):
    database, drive = library

    assert main(["--database", str(database), "--root", str(drive / "Old"), "--confirm",
                 "--expected", f"{drive / 'Old'}=2"]) == 0

    assert _current(database) == ["C.cbz", "D.cbz"]
    with database_connection(database) as connection:
        events = connection.execute("SELECT event_type, COUNT(*) FROM file_events GROUP BY 1").fetchall()
    assert [tuple(e) for e in events] == [("missing", 2)]


def test_a_root_that_still_exists_is_refused(library, capsys):
    database, drive = library

    assert main(["--database", str(database), "--root", str(drive / "Comix"), "--confirm",
                 "--expected", f"{drive / 'Comix'}=1"]) == 1

    assert "still exists" in capsys.readouterr().out
    assert len(_current(database)) == 4


def test_a_root_on_an_offline_drive_is_refused(library, capsys):
    database, drive = library
    offline = drive.parent / "unplugged" / "Old"

    assert main(["--database", str(database), "--root", str(offline)]) == 1

    assert "may be offline" in capsys.readouterr().out


@pytest.mark.parametrize("expected", [["--expected", "{old}=1"], ["--expected", "{old}=3"], []])
def test_a_count_that_differs_from_the_review_changes_nothing(library, expected):
    database, drive = library
    old = drive / "Old"

    code = main(["--database", str(database), "--root", str(old), "--confirm",
                 *[e.format(old=old) for e in expected]])

    assert code == 1
    assert len(_current(database)) == 4


def test_one_refused_root_retires_none_of_them(library):
    database, drive = library

    code = main(["--database", str(database), "--root", str(drive / "Old"), "--root", str(drive / "Old 2"),
                 "--confirm", "--expected", f"{drive / 'Old'}=2", "--expected", f"{drive / 'Old 2'}=9"])

    assert code == 1
    assert len(_current(database)) == 4


@pytest.mark.parametrize("second", ["{drive}/Old/A", "{drive}/OLD"])
def test_nested_or_repeated_roots_are_refused(library, second):
    # A nested root is refused because its parent (inside a gone root) can't be listed.
    database, drive = library

    assert main(["--database", str(database), "--root", str(drive / "Old"),
                 "--root", second.format(drive=drive)]) == 1
