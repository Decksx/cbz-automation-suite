"""Nightly sync: one night end to end on a throwaway library and database.

The real CLIs run as subprocesses, exactly as they would at 05:00, so these
tests exercise the reviewed guarded commands rather than a mock of them.
The hashing stages are switched off (``STAGES = ()``) except where a test
is about them, because their output depends on real comic archives.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest

from comic_automation.library import nightly_sync as ns
from comic_automation.library.cli import main as scan_main

NO_FREE_SPACE_CHECK = ("--minimum-free-space-gb", "0")


def _archive(path: Path, content: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _current(database: Path) -> list[str]:
    with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
        return sorted(p for (p,) in connection.execute("SELECT path FROM file_locations WHERE is_current = 1"))


def _names(database: Path) -> list[str]:
    return sorted(Path(p).name for p in _current(database))


def _prove(database: Path) -> None:
    """Store the SHA-256 and content signature the hashing stages would have.

    That stored evidence is what relocation_repair re-links a moved book by;
    a freshly scanned archive has none, so nothing could be repaired. Seeded
    the way tests/test_relocation_repair.py seeds it.
    """
    with sqlite3.connect(database) as connection:
        rows = connection.execute(
            "SELECT archive_id, path, file_size, modified_time_ns FROM file_locations WHERE is_current = 1").fetchall()
        for archive_id, path, size, mtime_ns in rows:
            digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
            connection.execute(
                "INSERT INTO archive_hashes (archive_id, algorithm, algorithm_version, digest, file_size,"
                " modified_time_ns, bytes_read) VALUES (?, 'sha256', '1', ?, ?, ?, ?)",
                (archive_id, digest, size, mtime_ns, size))
            connection.execute(
                "INSERT INTO archive_content_signatures (archive_id, algorithm, algorithm_version, digest,"
                " page_count, image_bytes, source_file_size, source_modified_time_ns)"
                " VALUES (?, 'ordered-page-sha256', '1', ?, 1, ?, ?, ?)",
                (archive_id, "sig-" + digest[:8], size, size, mtime_ns))


class Clock:
    """A clock that moves one second per call, so each night has its own folder."""

    def __init__(self):
        self.t = dt.datetime(2027, 1, 1, 5, 0, tzinfo=dt.timezone.utc)

    def __call__(self):
        self.t += dt.timedelta(seconds=1)
        return self.t


@pytest.fixture()
def night(tmp_path, monkeypatch):
    """A library of A, B and D scanned once, and a Config that will sync it."""
    monkeypatch.setattr(ns, "STAGES", ())
    library = tmp_path / "library"
    database = tmp_path / "db" / "inventory.db"
    database.parent.mkdir()
    for name in ("A", "B", "D"):
        _archive(library / f"{name}.cbz", f"bytes of {name}".encode())
    out = tmp_path / "first.json"
    assert scan_main(["--root", str(library), "--database", str(database), *NO_FREE_SPACE_CHECK,
                      "--json-output", str(out)]) == 0
    _prove(database)
    notices = []
    config = ns.Config(database=database, backup_dir=tmp_path / "backups", report_dir=tmp_path / "reports",
                       roots=(str(library),), exclusions=(), extra_scan_args=NO_FREE_SPACE_CHECK,
                       busy_check=lambda: "", notify=notices.append, now=Clock())
    return config, library, notices


def test_a_clean_night_relinks_registers_and_marks_missing(night):
    config, library, notices = night
    (library / "moved").mkdir()
    (library / "B.cbz").rename(library / "moved" / "B.cbz")
    (library / "D.cbz").unlink()
    _archive(library / "C.cbz", b"bytes of C")
    report = ns.run_night(config)
    assert report["status"] == "ok", report
    steps = {s["step"]: s for s in report["steps"]}
    assert steps["repair-apply"]["applied"] == 1 and steps["repair-apply"]["skipped"] == 0
    assert steps["scan"]["new"] == 1 and steps["scan"]["missing"] == 1
    assert _current(config.database) == sorted(str(p) for p in (
        library / "A.cbz", library / "moved" / "B.cbz", library / "C.cbz"))
    assert len(list(config.backup_dir.glob("nightly-*.db"))) == 1
    assert Path(report["report_path"]).is_file() and notices == []


def test_a_root_typed_with_forward_slashes_still_counts_its_books_for_the_cap(night):
    """Without host path rules the count is 0, and the cap silently drops to its floor."""
    config, library, notices = night
    config.roots = (str(library).replace("\\", "/"),)
    report = ns.run_night(config)
    assert report["status"] == "ok", report
    assert [s["current"] for s in report["steps"] if s["step"] == "dry-run"] == [3]


def test_relative_paths_mean_the_same_files_to_the_night_and_its_commands(night, tmp_path, monkeypatch):
    """The commands run from the repository; a relative path must not point somewhere else there."""
    config, library, notices = night
    monkeypatch.chdir(tmp_path)
    config.database = Path(config.database.relative_to(tmp_path))
    config.backup_dir, config.report_dir = Path("backups"), Path("reports")
    config.roots = ("library",)
    (library / "D.cbz").unlink()
    report = ns.run_night(config)
    assert report["status"] == "ok", report
    assert _names(tmp_path / config.database) == ["A.cbz", "B.cbz"]  # D's deletion seen via the relative root
    assert len(list((tmp_path / "backups").glob("nightly-*.db"))) == 1
    assert Path(report["report_path"]).parent == tmp_path / "reports"


def test_a_version_history_copy_is_never_a_relink_target(night):
    """B's only copy is under .stversions, which the scanner never walks.

    Re-linking to it would leave a current location no scan could retire,
    so B is left unresolved and the scan marks it missing instead.
    """
    config, library, notices = night
    config.exclusions = ()  # the built-in exclusions must apply anyway
    (library / ".stversions").mkdir()
    (library / "B.cbz").rename(library / ".stversions" / "B.cbz")
    report = ns.run_night(config)
    assert report["status"] == "ok", report
    assert not any(".stversions" in p for p in _current(config.database))
    assert "repair-apply" not in [s["step"] for s in report["steps"]]
    assert _names(config.database) == ["A.cbz", "D.cbz"]


def test_a_missing_root_skips_the_night_before_the_backup(night, tmp_path):
    config, library, notices = night
    config.roots = (str(library), str(tmp_path / "unplugged"))
    before = _current(config.database)
    report = ns.run_night(config)
    assert report["status"] == "skipped" and "unplugged" in report["reason"]
    assert not config.backup_dir.exists() and _current(config.database) == before
    assert [n["status"] for n in notices] == ["skipped"]


def test_camelia_running_skips_the_night(night):
    config, library, notices = night
    config.busy_check = lambda: "123: python camelia"
    (library / "D.cbz").unlink()
    before = _current(config.database)
    report = ns.run_night(config)
    assert report["status"] == "skipped" and "camelia" in report["reason"]
    assert _current(config.database) == before


def test_a_process_check_that_cannot_run_skips_the_night(night):
    config, library, notices = night

    def broken():
        raise RuntimeError("process query exited 1")
    config.busy_check = broken
    (library / "D.cbz").unlink()
    before = _current(config.database)
    report = ns.run_night(config)
    assert report["status"] == "skipped" and "process check failed" in report["reason"], report
    assert not config.backup_dir.exists() and _current(config.database) == before


class _Ran:
    def __init__(self, returncode, stdout, stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def test_the_process_query_refuses_a_failed_or_empty_result(monkeypatch):
    """A failed query must raise, never read as "nothing running"."""
    for ran in (_Ran(1, "", "Access denied"), _Ran(0, ""), _Ran(0, "  \n")):
        monkeypatch.setattr(ns.subprocess, "run", lambda *a, _r=ran, **k: _r)
        with pytest.raises(RuntimeError):
            ns._busy_processes(("camelia",))


def test_the_process_query_reads_a_lone_process_and_a_list(monkeypatch):
    lone = json.dumps({"ProcessId": 7, "CommandLine": "python camelia_app.py"})
    monkeypatch.setattr(ns.subprocess, "run", lambda *a, **k: _Ran(0, lone))
    assert ns._busy_processes(("camelia",)).startswith("7: ")
    many = json.dumps([{"ProcessId": 1, "CommandLine": "explorer"}, {"ProcessId": 2, "CommandLine": None}])
    monkeypatch.setattr(ns.subprocess, "run", lambda *a, **k: _Ran(0, many))
    assert ns._busy_processes(("camelia",)) == ""


def test_an_ambiguous_repair_skips_the_night_with_no_database_change(night):
    """Two byte-identical copies of a moved book: the plan can't choose, so nothing moves."""
    config, library, notices = night
    content = (library / "B.cbz").read_bytes()
    (library / "B.cbz").unlink()
    _archive(library / "x" / "B1.cbz", content)
    _archive(library / "y" / "B2.cbz", content)
    before = _current(config.database)
    report = ns.run_night(config)
    assert report["status"] == "skipped" and "ambiguous" in report["reason"], report
    assert _current(config.database) == before
    assert [s["step"] for s in report["steps"]] == ["preflight", "backup", "repair-plan"]


def test_a_root_over_its_cap_keeps_relinks_but_registers_and_marks_nothing(night):
    config, library, notices = night
    config.cap_minimum, config.cap_fraction = 0, 0.0
    (library / "moved").mkdir()
    (library / "B.cbz").rename(library / "moved" / "B.cbz")
    (library / "D.cbz").unlink()
    _archive(library / "C.cbz", b"bytes of C")
    report = ns.run_night(config)
    assert report["status"] == "held" and "over its cap of 0" in report["reason"], report
    # B's re-link is proven and stays; C isn't registered and D stays current.
    assert _current(config.database) == sorted(str(p) for p in (
        library / "A.cbz", library / "D.cbz", library / "moved" / "B.cbz"))
    assert "scan" not in [s["step"] for s in report["steps"]]


def test_the_cap_is_checked_for_every_root_before_any_real_scan(night, tmp_path):
    """The second root breaches its cap; the first root must not have been scanned for real."""
    config, library, notices = night
    other = tmp_path / "other"
    _archive(other / "E.cbz", b"bytes of E")
    assert scan_main(["--root", str(other), "--database", str(config.database), *NO_FREE_SPACE_CHECK]) == 0
    (other / "E.cbz").unlink()
    _archive(library / "C.cbz", b"bytes of C")
    config.roots = (str(library), str(other))
    config.cap_minimum, config.cap_fraction = 0, 0.0
    report = ns.run_night(config)
    assert report["status"] == "held" and str(other) in report["reason"]
    assert "C.cbz" not in _names(config.database)


def test_the_missing_cap_has_a_floor():
    config = ns.Config(database=Path("x"), backup_dir=Path("x"), report_dir=Path("x"))
    # Today's five roots: rounded to the nearest, floor 25 (board 314).
    assert [ns.missing_cap(n, config) for n in (42049, 36101, 4962, 5087, 252)] == [420, 361, 50, 51, 25]
    assert ns.missing_cap(2550, config) == 26  # a half rounds up


def test_old_nightly_backups_are_pruned_to_the_newest_seven(night):
    config, library, notices = night
    config.backup_dir.mkdir()
    for day in range(1, 10):
        (config.backup_dir / f"nightly-202612{day:02d}-050000.db").write_bytes(b"old")
    (config.backup_dir / "inspection-working.pre-catchup-20261231.db").write_bytes(b"keep")
    assert ns.run_night(config)["status"] == "ok"
    kept = sorted(p.name for p in config.backup_dir.glob("nightly-*.db"))
    assert len(kept) == 7 and kept[-1].startswith("nightly-20270101")
    assert (config.backup_dir / "inspection-working.pre-catchup-20261231.db").is_file()


def _fake(monkeypatch, results):
    """Replace subprocess runs: each call writes the JSON in *results* for its step and exits 0."""
    calls = []

    def run(config, args, log):
        calls.append(list(args))
        out = Path(args[args.index("--json-output") + 1]) if "--json-output" in args else None
        module = args[1]
        key = ("dry" if "--dry-run" in args else "scan") if module.endswith("library.cli") else module
        code, body = results.get(key, (0, {}))
        if out is not None and body is not None:
            out.write_text(json.dumps(body), encoding="utf-8")
        log.write_text("", encoding="utf-8")
        return code
    monkeypatch.setattr(ns, "_run", run)
    return calls


DRY = {"new": 0, "missing": 0, "errors": 0, "missing_skipped": None, "missing_digest": "e"}
STAGE_OK = {"processed": 0, "succeeded": 0, "terminally_failed": 0}


def test_the_repair_plan_is_built_once_and_that_plan_is_applied(night, monkeypatch):
    """The witness for single planning: apply gets the very list the one plan produced."""
    config, library, notices = night
    (library / "moved").mkdir()
    (library / "B.cbz").rename(library / "moved" / "B.cbz")
    plans, applied_with = [], []
    real_plan, real_apply = ns.plan_repairs, ns.apply_repairs

    def plan(*args, **kwargs):
        plans.append(real_plan(*args, **kwargs))
        return plans[-1]

    def apply(connection, repairs):
        applied_with.append(repairs)
        return real_apply(connection, repairs)
    monkeypatch.setattr(ns, "plan_repairs", plan)
    monkeypatch.setattr(ns, "apply_repairs", apply)
    report = ns.run_night(config)
    assert report["status"] == "ok", report
    assert len(plans) == 1 and len(applied_with) == 1
    assert applied_with[0] is plans[0].repairs and len(plans[0].repairs) == 1
    assert str(library / "moved" / "B.cbz") in _current(config.database)


def test_an_apply_with_a_skipped_repair_fails_the_night(night, monkeypatch):
    config, library, notices = night
    (library / "moved").mkdir()
    (library / "B.cbz").rename(library / "moved" / "B.cbz")
    # The planned count was applied, but a skip sits beside it: still not clean.
    monkeypatch.setattr(ns, "apply_repairs", lambda connection, repairs: {
        "applied": list(repairs), "skipped": [{"reason": "test"}]})
    report = ns.run_night(config)
    assert report["status"] == "failed" and "skipped 1" in report["reason"], report
    assert [n["status"] for n in notices] == ["failed"]


def test_a_dry_run_read_error_holds_the_night(night, monkeypatch):
    config, library, notices = night
    _fake(monkeypatch, {
        "comic_automation.database.backup_cli": (0, {"verified": True}),
        "dry": (0, {**DRY, "errors": 1, "missing_skipped": "errors", "missing_digest": None}),
    })
    report = ns.run_night(config)
    assert report["status"] == "held" and "not clean" in report["reason"]


def test_an_unverified_backup_skips_the_night(night, monkeypatch):
    config, library, notices = night
    _fake(monkeypatch, {"comic_automation.database.backup_cli": (0, {"verified": False})})
    assert ns.run_night(config)["status"] == "skipped"


def test_the_stages_run_bounded_and_never_perceptual(night, monkeypatch):
    config, library, notices = night
    monkeypatch.setattr(ns, "STAGES", ns.__dict__["_ALL_STAGES"])
    config.stage_limit = 17
    calls = _fake(monkeypatch, {
        "comic_automation.database.backup_cli": (0, {"verified": True}),
        "dry": (0, DRY),
        "scan": (0, {**DRY, "changed": 0, "unchanged": 3}),
        **{module: (0, STAGE_OK) for _, module, _, _ in ns._ALL_STAGES},
    })
    report = ns.run_night(config)
    assert report["status"] == "ok", report["reason"]
    stage_calls = [c for c in calls if c[1].startswith("comic_automation.archive")]
    assert [c[1] for c in stage_calls] == [
        "comic_automation.archive.cli", "comic_automation.archive.hash_cli", "comic_automation.archive.page_hash_cli"]
    assert all(c[c.index("--limit") + 1] == "17" for c in stage_calls)
    assert not any("perceptual" in " ".join(c) for c in calls)


# The stage tests below run the real stage CLIs. The fixture's A, B and D
# are plain bytes, not zip files, so inspection fails each of them as a
# corrupt archive; _book makes one that inspects and hashes cleanly.

def _book(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("001.png", b"page one")
    return path


def _stage_steps(report: dict) -> list[dict]:
    return [s for s in report["steps"] if s["step"] == "stage"]


def test_corrupt_books_on_disk_beside_a_success_end_the_night_on_attention(night, monkeypatch):
    """The stage CLI exits 0 here; only the failure count shows anything went wrong."""
    config, library, notices = night
    monkeypatch.setattr(ns, "STAGES", ns._ALL_STAGES)
    _book(library / "good.cbz")
    report = ns.run_night(config)
    assert report["status"] == "attention", report
    assert "inspect: 3 on-disk" in report["reason"]
    inspect = _stage_steps(report)[0]
    assert inspect["exit"] == 0 and inspect["succeeded"] == 1 and inspect["on_disk_failures"] == 3
    assert [s["stage"] for s in _stage_steps(report)] == ["inspect", "archive-sha", "page-sha"]
    assert [n["status"] for n in notices] == ["attention"]


def test_a_stage_with_no_success_and_on_disk_failures_stops_before_the_next_stage(night, monkeypatch):
    config, library, notices = night
    monkeypatch.setattr(ns, "STAGES", ns._ALL_STAGES)
    report = ns.run_night(config)
    assert report["status"] == "failed" and "stage inspect" in report["reason"], report
    assert [s["stage"] for s in _stage_steps(report)] == ["inspect"]
    assert [n["status"] for n in notices] == ["failed"]


def test_too_many_on_disk_failures_stop_the_night_even_beside_successes(night, monkeypatch):
    config, library, notices = night
    monkeypatch.setattr(ns, "STAGES", ns._ALL_STAGES)
    monkeypatch.setattr(ns, "STAGE_FAILURE_LIMIT", 2)
    _book(library / "good.cbz")
    report = ns.run_night(config)
    assert report["status"] == "failed" and "3 on-disk" in report["reason"], report
    assert [s["stage"] for s in _stage_steps(report)] == ["inspect"]


def test_failed_jobs_for_books_no_longer_on_disk_do_not_count(night, monkeypatch):
    """A, B and D are deleted, so the night marks them missing and their
    queued inspect jobs fail. Those failures are expected and exempt; only
    the new good book counts, and it succeeds."""
    config, library, notices = night
    monkeypatch.setattr(ns, "STAGES", ns._ALL_STAGES)
    for name in ("A", "B", "D"):
        (library / f"{name}.cbz").unlink()
    _book(library / "good.cbz")
    report = ns.run_night(config)
    assert report["status"] == "ok", report
    inspect = _stage_steps(report)[0]
    assert inspect["succeeded"] == 1 and inspect["on_disk_failures"] == 0
    with sqlite3.connect(config.database) as connection:
        stale = connection.execute("SELECT COUNT(*) FROM jobs WHERE job_type = 'inspect_archive'"
                                   " AND failure_category IS NOT NULL").fetchone()[0]
    assert stale == 3  # the failures happened; they just weren't counted


def test_failures_from_an_earlier_night_are_not_counted_again(night, monkeypatch):
    """Last night's corrupt books stay failed in the queue; tonight only judges tonight's jobs."""
    config, library, notices = night
    monkeypatch.setattr(ns, "STAGES", ns._ALL_STAGES)
    _book(library / "good.cbz")
    assert ns.run_night(config)["status"] == "attention"
    # Age every job, so a same-second rerun can't blur "tonight" in the test.
    with sqlite3.connect(config.database) as connection:
        connection.execute("UPDATE jobs SET updated_at = '2000-01-01 00:00:00'")
    report = ns.run_night(config)
    assert _stage_steps(report)[0]["on_disk_failures"] == 0, report


def test_a_stage_that_writes_no_report_fails_the_night(night, monkeypatch):
    config, library, notices = night
    monkeypatch.setattr(ns, "STAGES", ns._ALL_STAGES)
    _fake(monkeypatch, {
        "comic_automation.database.backup_cli": (0, {"verified": True}),
        "dry": (0, DRY),
        "scan": (0, {**DRY, "changed": 0, "unchanged": 3}),
        "comic_automation.archive.cli": (0, None),  # exit 0, but no JSON written
    })
    report = ns.run_night(config)
    assert report["status"] == "failed" and "stage inspect" in report["reason"], report
    assert [s["stage"] for s in _stage_steps(report)] == ["inspect"]
