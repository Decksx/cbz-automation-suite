"""Missing marks are made only from a complete, reviewed walk.

Code item (a) of docs/database_catchup_plan.md. A missing mark can't be
undone cleanly by a rescan (a returning path is treated as changed, which
clears its stored hashes), so:

- a scan that hit any read or enumeration error marks nothing missing;
- a read-only ``--dry-run`` reports the planned set and its digest;
- ``--expected-missing-digest`` marks exactly that set, or none.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from comic_automation.database.connection import database_connection
from comic_automation.library import cli as library_cli
from comic_automation.library import repository as library_repository
from comic_automation.library.cli import main
from comic_automation.library.discovery import discover_archives
from comic_automation.library.repository import missing_digest, scan_library


def _archive(path: Path, content: bytes = b"bytes") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _current(database: Path) -> list[str]:
    with database_connection(database) as connection:
        return sorted(Path(r[0]).name for r in connection.execute(
            "SELECT path FROM file_locations WHERE is_current = 1"))


def _run(library: Path, database: Path, tmp_path: Path, *extra: str) -> tuple[int, dict]:
    output = tmp_path / "out.json"
    code = main(["--root", str(library), "--database", str(database), "--minimum-free-space-gb", "0",
                 "--json-output", str(output), *extra])
    return code, json.loads(output.read_text(encoding="utf-8"))


def _with_one_error(module, monkeypatch):
    """Make the walk in *module* report one read error, as an unreadable folder would."""
    def walk(root, **kwargs):
        yield from discover_archives(root, **kwargs)
        kwargs["on_error"](Path(root) / "unreadable", PermissionError("denied"))
    monkeypatch.setattr(module, "discover_archives", walk)


@pytest.fixture()
def scanned(tmp_path: Path):
    """A library scanned once with A and B; then B is deleted and C added."""
    library = tmp_path / "library"
    database = tmp_path / "inventory.db"
    _archive(library / "A.cbz")
    b = _archive(library / "B.cbz")
    assert _run(library, database, tmp_path)[0] == 0
    b.unlink()
    _archive(library / "C.cbz")
    return library, database


def test_a_scan_with_a_read_error_marks_nothing_missing(scanned, monkeypatch):
    library, database = scanned
    _with_one_error(library_repository, monkeypatch)

    with database_connection(database) as connection:
        summary = scan_library(connection, library)

    assert (summary.errors, summary.missing, summary.missing_skipped) == (1, 0, "errors")
    assert _current(database) == ["A.cbz", "B.cbz", "C.cbz"]


def test_the_dry_run_reports_the_plan_and_writes_nothing(scanned, tmp_path):
    library, database = scanned
    # Rollback-journal mode, so a writable open (which sets WAL) shows up.
    sqlite3.connect(database).execute("PRAGMA journal_mode = DELETE").fetchone()
    before = database.read_bytes()

    code, out = _run(library, database, tmp_path, "--dry-run")

    assert code == 0
    assert (out["new"], out["missing"], out["missing_skipped"]) == (1, 1, None)
    assert len(out["missing_digest"]) == 64
    assert database.read_bytes() == before
    assert sqlite3.connect(database).execute("PRAGMA journal_mode").fetchone()[0] == "delete"


def test_the_reviewed_digest_marks_exactly_that_set(scanned, tmp_path):
    library, database = scanned
    digest = _run(library, database, tmp_path, "--dry-run")[1]["missing_digest"]

    code, out = _run(library, database, tmp_path, "--expected-missing-digest", digest)

    assert code == 0
    assert (out["missing"], out["missing_skipped"], out["missing_digest"]) == (1, None, digest)
    assert _current(database) == ["A.cbz", "C.cbz"]


def test_a_stale_digest_marks_nothing_but_still_registers(scanned, tmp_path):
    library, database = scanned
    digest = _run(library, database, tmp_path, "--dry-run")[1]["missing_digest"]
    (library / "A.cbz").unlink()  # the set changed after the review

    code, out = _run(library, database, tmp_path, "--expected-missing-digest", digest)

    assert code == 2
    assert (out["missing"], out["missing_skipped"]) == (0, "digest mismatch")
    assert _current(database) == ["A.cbz", "B.cbz", "C.cbz"]


def test_a_reviewed_digest_is_refused_after_a_read_error(scanned, tmp_path, monkeypatch):
    library, database = scanned
    digest = _run(library, database, tmp_path, "--dry-run")[1]["missing_digest"]
    _with_one_error(library_repository, monkeypatch)

    code, out = _run(library, database, tmp_path, "--expected-missing-digest", digest)

    assert code == 2
    assert out["missing_skipped"] == "errors"
    assert _current(database) == ["A.cbz", "B.cbz", "C.cbz"]


def test_a_dry_run_with_a_read_error_gives_no_digest(scanned, tmp_path, monkeypatch):
    library, database = scanned
    _with_one_error(library_cli, monkeypatch)

    code, out = _run(library, database, tmp_path, "--dry-run")

    assert code == 0
    assert (out["missing_digest"], out["missing_skipped"]) == (None, "errors")


def test_a_commit_during_the_dry_run_plan_gives_no_digest(scanned, tmp_path, monkeypatch):
    """Connector P1 on 90764c2: the plan's queries share one guarded read.
    Another connection commits inside the window (through cli's quick_check
    binding), data_version moves, and no digest is issued, so a real run
    can't apply missing marks from a plan that mixed two states."""
    library, database = scanned
    real_check = library_cli.quick_check

    def check_then_commit(connection):
        writer = sqlite3.connect(database)
        writer.execute("UPDATE file_locations SET is_current = 0 WHERE path LIKE '%B.cbz'")
        writer.commit()
        writer.close()
        return real_check(connection)

    monkeypatch.setattr(library_cli, "quick_check", check_then_commit)

    code, out = _run(library, database, tmp_path, "--dry-run")

    assert (out["missing_digest"], out["missing_skipped"]) == (None, "database_changed")


def _two_spellings(database: Path, library: Path) -> None:
    """Track two spellings of one path; resolve() would fold them into one."""
    with database_connection(database) as connection:
        for spelling in ("ISSUE.cbz", "issue.CBZ"):
            archive_id = connection.execute("INSERT INTO archive_files (file_size) VALUES (1)").lastrowid
            connection.execute(
                "INSERT INTO file_locations (archive_id, path, is_current, file_size, modified_time_ns)"
                " VALUES (?, ?, 0, 1, 1)", (archive_id, str(library.resolve() / spelling)))


@pytest.mark.parametrize("setup", ["ambiguous", "case_only_rename"])
def test_the_dry_run_counts_new_files_the_way_the_live_scan_registers_them(tmp_path, setup):
    """Connector P2 on 9f6971b: a folded-key match isn't always a known file.
    With two tracked spellings record_archive can't pick one, so it registers
    a new archive; a real case-only rename reuses the location. The dry
    run's `new` must agree with the live scan either way."""
    library, database = tmp_path / "library", tmp_path / "inventory.db"
    if setup == "ambiguous":
        _archive(library / "A.cbz")
        assert _run(library, database, tmp_path)[0] == 0
        _two_spellings(database, library)
        _archive(library / "Issue.cbz")
    else:
        old = _archive(library / "Issue ch. 2.cbz")
        assert _run(library, database, tmp_path)[0] == 0
        old.rename(old.with_name("Issue Ch. 2.cbz"))

    dry = _run(library, database, tmp_path, "--dry-run")[1]["new"]
    live = _run(library, database, tmp_path)[1]["new"]

    assert dry == live == (1 if setup == "ambiguous" else 0)


def test_the_digest_names_the_set_not_its_order():
    a, b = (1, 10, r"X:\A.cbz"), (2, 20, r"X:\B.cbz")
    assert missing_digest([a, b]) == missing_digest([b, a])
    assert missing_digest([a, b]) != missing_digest([a])
    assert missing_digest([a]) != missing_digest([(1, 11, r"X:\A.cbz")])
