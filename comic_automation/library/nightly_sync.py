"""Nightly database sync (docs/database_catchup_plan.md step 6).

Runs the manual catch-up procedure unattended, in the same order and
through the same guarded commands, so that the database keeps up with the
library without anyone remembering to run it:

1. preflight: every root exists, nothing that writes library files or the
   database (Camelia) is running;
2. a verified ``backup_cli`` copy, with old nightly copies pruned;
3. ``relocation_repair``: a read-only plan, then ``--confirm`` with that
   plan's own count and digest;
4. a ``--dry-run`` scan of **every** root, each checked against the
   per-root missing cap, before any real scan runs;
5. the real scan of each root with its own ``--expected-missing-digest``;
6. one bounded batch each of inspection, archive SHA and page SHA. Never
   the perceptual stage, which stays operator-only.

Each step's outcome is read from its JSON report, never from its exit code
alone, and the run stops at the first step that doesn't come out clean.
The night's report is written as JSON whether or not it succeeds, and a
skipped or failed night is announced through an optional notifier.

What a bad night leaves behind (the policy David approves on board 314):

- ``skipped``: a root is missing, Camelia is running, the backup isn't
  verified, or the repair plan has an ambiguous item. Nothing in the
  database changes (the backup file is the only write).
- ``held``: a dry run had a read error, issued no digest, or would mark
  more than its root's cap missing. The re-links from step 3 stay,
  because each is proven by SHA-256 and the dry runs can only count
  missing books correctly after them. Nothing is registered or marked
  missing.
- ``failed``: a command exited non-zero or its report disagreed with the
  plan after writes had started. The night's backup is the way back.

The commands run as subprocesses of this repository's own CLIs rather
than in-process, so the nightly path is the reviewed manual path, not a
second implementation of it.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import sqlite3
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from ..database.read_guards import read_consistent_snapshot

DEFAULT_ROOTS = (
    r"X:\Comix",
    r"X:\Manga",
    r"D:\Comics\Graphic Novels",
    r"D:\Comics\DC",
    r"D:\Comics\Marvel",
)
DEFAULT_EXCLUSIONS = ("_quarantine_merge_2026-11-20", "_quarantine_merge_2026-12-12")
BACKUP_PREFIX = "nightly-"


class NightStopped(Exception):
    """Ends the night at the current step with a status and a reason."""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass
class Config:
    """Everything one night needs. Defaults are the approved production scope."""

    database: Path
    backup_dir: Path
    report_dir: Path
    roots: Sequence[str] = DEFAULT_ROOTS
    exclusions: Sequence[str] = DEFAULT_EXCLUSIONS
    keep_backups: int = 7
    cap_fraction: float = 0.01
    cap_minimum: int = 25
    stage_limit: int = 2000
    python: str = sys.executable
    repository: Path = Path(__file__).resolve().parents[2]
    extra_scan_args: Sequence[str] = ()
    # Returns a description of any process that must not run during the
    # night (Camelia), or "" when the coast is clear.
    busy_check: Callable[[], str] = field(default=lambda: _busy_processes(("camelia", "autodecen")))
    notify: Callable[[dict], None] | None = None
    now: Callable[[], _dt.datetime] = field(default=lambda: _dt.datetime.now(_dt.timezone.utc))


def missing_cap(current: int, config: Config) -> int:
    """The most current locations one root may lose in a night.

    A larger number almost always means a reorganisation or an unplugged
    drive rather than ordinary deletes, so it waits for a person. The share
    is rounded to the nearest whole number with halves rounding up (so
    4,962 gives 50, not 49), the rule stated on board 314.
    """
    return max(config.cap_minimum, int(current * config.cap_fraction + 0.5))


def run_night(config: Config) -> dict:
    """Run one night and return its report. Never raises for a bad night."""
    stamp = config.now().strftime("%Y%m%d-%H%M%S")
    work = config.report_dir / f"nightly-{stamp}"
    work.mkdir(parents=True, exist_ok=False)
    report: dict = {"started": config.now().isoformat(), "database": str(config.database),
                    "roots": list(config.roots), "steps": [], "status": "running"}
    try:
        _preflight(config, report)
        _backup(config, report, stamp, work)
        _repair(config, report, work)
        dry = _dry_runs(config, report, work)
        _scans(config, report, work, dry)
        _stages(config, report, work)
        report["status"], report["reason"] = "ok", None
    except NightStopped as stop:
        report["status"], report["reason"] = stop.status, stop.reason
    except Exception as error:  # a bug here must still produce a report and a notice
        report["status"], report["reason"] = "failed", f"{type(error).__name__}: {error}"
    report["finished"] = config.now().isoformat()
    report["report_path"] = str(config.report_dir / f"nightly-{stamp}.json")
    Path(report["report_path"]).write_text(json.dumps(report, indent=2), encoding="utf-8")
    if report["status"] != "ok" and config.notify is not None:
        try:
            config.notify(report)
        except Exception as error:
            report["notify_error"] = f"{type(error).__name__}: {error}"
    return report


def _step(report: dict, name: str, **facts) -> dict:
    entry = {"step": name, **facts}
    report["steps"].append(entry)
    return entry


def _run(config: Config, args: Sequence[str], log: Path) -> int:
    """Run one of this repository's CLIs, capturing its output to *log*."""
    with open(log, "w", encoding="utf-8") as out:
        return subprocess.run([config.python, *args], cwd=config.repository,
                              stdout=out, stderr=subprocess.STDOUT).returncode


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _preflight(config: Config, report: dict) -> None:
    absent = [root for root in config.roots if not Path(root).is_dir()]
    busy = config.busy_check()
    _step(report, "preflight", absent_roots=absent, busy=busy or None)
    if absent:
        raise NightStopped("skipped", "root missing or unreadable: " + ", ".join(absent))
    if busy:
        raise NightStopped("skipped", "busy: " + busy)


def _backup(config: Config, report: dict, stamp: str, work: Path) -> None:
    config.backup_dir.mkdir(parents=True, exist_ok=True)
    target = config.backup_dir / f"{BACKUP_PREFIX}{stamp}.db"
    out = work / "backup.json"
    code = _run(config, ["-m", "comic_automation.database.backup_cli", "--database", str(config.database),
                         "--backup", str(target), "--json-output", str(out)], work / "backup.log")
    verified = code == 0 and out.is_file() and _load(out).get("verified") is True
    _step(report, "backup", exit=code, verified=verified, backup=str(target))
    if not verified:
        raise NightStopped("skipped", "backup not verified")
    # Prune only after a verified new copy exists, and only our own names.
    copies = sorted(config.backup_dir.glob(f"{BACKUP_PREFIX}*.db"))
    for old in copies[:-config.keep_backups]:
        for suffix in ("", "-wal", "-shm"):
            Path(str(old) + suffix).unlink(missing_ok=True)


def _repair_args(config: Config) -> list[str]:
    args = ["-m", "comic_automation.library.relocation_repair", "--database", str(config.database)]
    for root in config.roots:
        args += ["--root", root]
    for name in config.exclusions:
        args += ["--exclude", name]
    return args


def _repair(config: Config, report: dict, work: Path) -> None:
    plan_json = work / "repair-plan.json"
    code = _run(config, [*_repair_args(config), "--json-output", str(plan_json)], work / "repair-plan.log")
    if code != 0 or not plan_json.is_file():
        _step(report, "repair-plan", exit=code)
        raise NightStopped("skipped", "repair plan failed")
    plan = _load(plan_json)
    count, ambiguous, digest = len(plan["repairs"]), len(plan["ambiguous"]), plan["plan_digest"]
    _step(report, "repair-plan", exit=code, repairs=count, ambiguous=ambiguous,
          unresolved=len(plan["unresolved"]), digest=digest)
    if ambiguous:
        raise NightStopped("skipped", f"{ambiguous} ambiguous repair(s)")
    if not count:
        return
    apply_json = work / "repair-apply.json"
    code = _run(config, [*_repair_args(config), "--confirm", "--expected-count", str(count),
                         "--plan-digest", digest, "--json-output", str(apply_json)], work / "repair-apply.log")
    applied = skipped = None
    if apply_json.is_file():
        result = _load(apply_json).get("applied") or {}
        applied, skipped = len(result.get("applied", [])), len(result.get("skipped", []))
    _step(report, "repair-apply", exit=code, applied=applied, skipped=skipped)
    # Exit 0 isn't proof on its own: a skipped item can sit beside committed repairs.
    if code != 0 or applied != count or skipped != 0:
        raise NightStopped("failed", f"repair apply not clean (exit {code}, applied {applied}, skipped {skipped})")


def _scan_args(config: Config, root: str, out: Path) -> list[str]:
    args = ["-m", "comic_automation.library.cli", "--root", root, "--database", str(config.database)]
    for name in config.exclusions:
        args += ["--exclude-directory", name]
    return [*args, *config.extra_scan_args, "--json-output", str(out)]


def _current_by_root(config: Config) -> dict[str, int]:
    """Current locations under each root, from one WAL-aware read."""
    def read(connection: sqlite3.Connection) -> dict[str, int]:
        paths = [p.lower() for (p,) in connection.execute(
            "SELECT path FROM file_locations WHERE is_current = 1")]
        return {root: sum(1 for p in paths if p.startswith(root.lower().rstrip("\\") + "\\"))
                for root in config.roots}
    return read_consistent_snapshot(config.database, read, context="nightly caps").result


def _dry_runs(config: Config, report: dict, work: Path) -> dict[str, dict]:
    """Dry-run every root and check every cap before any real scan writes."""
    current = _current_by_root(config)
    results = {}
    for index, root in enumerate(config.roots):
        out = work / f"dry-{index}.json"
        code = _run(config, [*_scan_args(config, root, out), "--dry-run"], work / f"dry-{index}.log")
        dry = _load(out) if out.is_file() else {}
        cap = missing_cap(current[root], config)
        _step(report, "dry-run", root=root, exit=code, new=dry.get("new"), missing=dry.get("missing"),
              cap=cap, current=current[root], errors=dry.get("errors"),
              missing_skipped=dry.get("missing_skipped"), digest=dry.get("missing_digest"))
        if code != 0 or dry.get("errors") or dry.get("missing_skipped") or not dry.get("missing_digest"):
            raise NightStopped("held", f"dry run for {root} not clean")
        if dry["missing"] > cap:
            raise NightStopped("held", f"{root} would mark {dry['missing']} missing, over its cap of {cap}")
        results[root] = dry
    return results


def _scans(config: Config, report: dict, work: Path, dry: dict[str, dict]) -> None:
    for index, root in enumerate(config.roots):
        out = work / f"scan-{index}.json"
        code = _run(config, [*_scan_args(config, root, out), "--expected-missing-digest",
                             dry[root]["missing_digest"]], work / f"scan-{index}.log")
        scan = _load(out) if out.is_file() else {}
        _step(report, "scan", root=root, exit=code, **{k: scan.get(k) for k in (
            "new", "changed", "unchanged", "missing", "errors", "missing_skipped", "jobs_queued")})
        clean = (code == 0 and not scan.get("errors") and not scan.get("missing_skipped")
                 and scan.get("missing") == dry[root]["missing"])
        if not clean:
            raise NightStopped("failed", f"scan of {root} not clean")


STAGES = (
    ("inspect", "comic_automation.archive.cli", ()),
    ("archive-sha", "comic_automation.archive.hash_cli", ("--enqueue-missing",)),
    ("page-sha", "comic_automation.archive.page_hash_cli", ("--enqueue-missing",)),
)
_ALL_STAGES = STAGES  # tests switch STAGES off and back on through this


def _stages(config: Config, report: dict, work: Path) -> None:
    for name, module, extra in STAGES:
        out = work / f"stage-{name}.json"
        code = _run(config, ["-m", module, "--database", str(config.database), *extra,
                             "--limit", str(config.stage_limit), "--json-output", str(out)],
                    work / f"stage-{name}.log")
        _step(report, "stage", stage=name, exit=code, result=_load(out) if out.is_file() else None)
        if code != 0:
            raise NightStopped("failed", f"stage {name} exited {code}")


def _busy_processes(words: Sequence[str]) -> str:
    """Command lines of running processes that mention any of *words* (Windows)."""
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"],
        capture_output=True, text=True, encoding="utf-8")
    hits = []
    for proc in json.loads(result.stdout or "[]"):
        line = (proc.get("CommandLine") or "")
        if any(w in line.lower() for w in words) and "nightly_sync" not in line:
            hits.append(f"{proc.get('ProcessId')}: {line[:120]}")
    return "; ".join(hits)


def _hive_notify(report: dict) -> None:
    """Tell the operator on the hive about a night that didn't come out clean."""
    text = (f"@admin Nightly database sync {report['status']}: {report['reason']}. "
            f"Report: {report.get('report_path', '')}")
    subprocess.run([sys.executable, r"C:\swarm-prod\agent-swarm\lead_chat.py", "post",
                    "--as", "claude-lead", text], capture_output=True, text=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--backup-dir", type=Path, required=True)
    parser.add_argument("--report-dir", type=Path, required=True)
    parser.add_argument("--root", action="append", dest="roots", help="Repeat per root (default: the five approved).")
    parser.add_argument("--exclude", action="append", dest="exclusions")
    parser.add_argument("--stage-limit", type=int, default=2000)
    parser.add_argument("--notify-hive", action="store_true", help="Post skipped or failed nights to the hive.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = Config(database=args.database, backup_dir=args.backup_dir, report_dir=args.report_dir,
                    roots=tuple(args.roots or DEFAULT_ROOTS),
                    exclusions=tuple(args.exclusions or DEFAULT_EXCLUSIONS),
                    stage_limit=args.stage_limit, notify=_hive_notify if args.notify_hive else None)
    report = run_night(config)
    print(json.dumps({k: report[k] for k in ("status", "reason")}))
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
