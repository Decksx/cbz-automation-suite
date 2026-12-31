"""Retiring the locations under library roots that are gone (plan step 4)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from comic_automation.database.connection import database_connection
from comic_automation.database.migrations import apply_migrations
from comic_automation.library import retire_roots
from comic_automation.library.retire_roots import main


MIGRATIONS = Path(__file__).resolve().parents[1] / "comic_automation" / "database" / "migrations"


def _digest(database: Path, *roots: Path, capsys) -> str:
    """Run the read-only report and return the plan digest it printed."""
    assert main(["--database", str(database), *[a for r in roots for a in ("--root", str(r))]]) == 0
    line = next(l for l in capsys.readouterr().out.splitlines() if l.startswith("Plan digest: "))
    return line.removeprefix("Plan digest: ")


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


def test_confirm_retires_exactly_the_reviewed_locations(library, capsys):
    database, drive = library
    digest = _digest(database, drive / "Old", capsys=capsys)

    assert main(["--database", str(database), "--root", str(drive / "Old"), "--confirm",
                 "--expected", f"{drive / 'Old'}=2", "--plan-digest", digest]) == 0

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


@pytest.mark.parametrize("expected", [["--expected", "{old}=1"], ["--expected", "{old}=3"], [],
                                      ["--expected", "{old}=2"]])
def test_a_count_or_digest_that_differs_from_the_review_changes_nothing(library, expected, capsys):
    # The last case has the right count but no --plan-digest.
    database, drive = library
    old = drive / "Old"
    digest = _digest(database, old, capsys=capsys)
    with_digest = ["--plan-digest", digest] if expected and expected[1] != "{old}=2" else []

    code = main(["--database", str(database), "--root", str(old), "--confirm",
                 *[e.format(old=old) for e in expected], *with_digest])

    assert code == 1
    assert len(_current(database)) == 4


def test_the_same_count_with_different_rows_is_refused(library, capsys):
    """Connector P1 on 1682d52: a location that moves after the report,
    replaced by another under the same root, keeps the count but isn't the
    reviewed plan. The digest catches it and nothing is retired."""
    database, drive = library
    old = drive / "Old"
    digest = _digest(database, old, capsys=capsys)
    with database_connection(database) as connection:
        connection.execute("UPDATE file_locations SET path = ? WHERE path = ?",
                           (str(old / "A" / "replacement.cbz"), str(old / "B.cbz")))

    code = main(["--database", str(database), "--root", str(old), "--confirm",
                 "--expected", f"{old}=2", "--plan-digest", digest])

    assert code == 1
    assert "differ from the reviewed report" in capsys.readouterr().out
    assert len(_current(database)) == 4


def test_a_location_under_a_built_in_exclusion_is_neither_counted_nor_retired(library, capsys):
    """Connector P2 on 1682d52: mark_missing skips .stversions, so counting it
    made the reviewed count fail at apply time and roll everything back."""
    database, drive = library
    old = drive / "Old"
    with database_connection(database) as connection:
        archive_id = connection.execute("INSERT INTO archive_files (file_size) VALUES (1)").lastrowid
        connection.execute(
            "INSERT INTO file_locations (archive_id, path, is_current, file_size, modified_time_ns)"
            " VALUES (?, ?, 1, 1, 1)", (archive_id, str(old / ".stversions" / "V.cbz")))
    digest = _digest(database, old, capsys=capsys)

    assert main(["--database", str(database), "--root", str(old), "--confirm",
                 "--expected", f"{old}=2", "--plan-digest", digest]) == 0

    assert _current(database) == ["C.cbz", "D.cbz", "V.cbz"]


def test_a_commit_during_the_report_refuses_it(library, monkeypatch, capsys):
    """Connector P2 on 1682d52: the report is one guarded snapshot. Another
    connection commits inside the window (through the module's quick_check
    binding), data_version moves, and the report is refused."""
    database, drive = library
    real_check = retire_roots.quick_check

    def check_then_commit(connection):
        writer = sqlite3.connect(database)
        writer.execute("UPDATE file_locations SET is_current = 0 WHERE path LIKE '%B.cbz'")
        writer.commit()
        writer.close()
        return real_check(connection)

    monkeypatch.setattr(retire_roots, "quick_check", check_then_commit)

    assert main(["--database", str(database), "--root", str(drive / "Old")]) == 1
    assert "Plan digest" not in capsys.readouterr().out


def test_one_refused_root_retires_none_of_them(library):
    database, drive = library

    code = main(["--database", str(database), "--root", str(drive / "Old"), "--root", str(drive / "Old 2"),
                 "--confirm", "--expected", f"{drive / 'Old'}=2", "--expected", f"{drive / 'Old 2'}=9",
                 "--plan-digest", "0" * 64])

    assert code == 1
    assert len(_current(database)) == 4


@pytest.mark.parametrize("second", ["{drive}/Old/A", "{drive}/OLD"])
def test_nested_or_repeated_roots_are_refused(library, second):
    # A nested root is refused because its parent (inside a gone root) can't be listed.
    database, drive = library

    assert main(["--database", str(database), "--root", str(drive / "Old"),
                 "--root", second.format(drive=drive)]) == 1
