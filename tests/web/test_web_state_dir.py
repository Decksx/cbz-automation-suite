"""The G: state directory guards (design §4.2): every refusal, privacy, the
single-console lock and the identity pin. All tests use temporary directories,
never G:."""

from __future__ import annotations

import os
import sqlite3
import subprocess

import pytest

from comic_automation.web import acl
from comic_automation.web import state_dir as sd
from comic_automation.web.state_dir import StateDirRefused, init_state_dir, open_state_dir, state_dir_from_env
from web_support import private_dir

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows ACLs and junctions")


@pytest.fixture
def state(tmp_path):
    """A state directory prepared by the operator's --init-state-dir step."""
    return private_dir(tmp_path / "web-console")


def _toml(path, text):
    # The tests write paths as TOML literal strings ('...'), which keep
    # backslashes exactly as written, so no escaping is needed.
    (path / "console.toml").write_text(text, encoding="utf-8")


def test_production_default_is_g_and_the_override_is_the_test_variable():
    assert str(state_dir_from_env({})) == r"G:\ComicAutomation\web-console"
    assert str(state_dir_from_env({"CBZ_WEB_CONSOLE_HOME": r"C:\t\s"})) == r"C:\t\s"


def test_a_missing_directory_is_refused_not_created(tmp_path):
    missing = tmp_path / "web-console"
    with pytest.raises(StateDirRefused, match="does not exist.*--init-state-dir"):
        open_state_dir(missing, environ={})
    assert not missing.exists()  # a remounted drive must not get a fresh, second ledger


def test_init_creates_a_private_directory_but_never_its_parent(tmp_path):
    made = init_state_dir(tmp_path / "web-console")
    assert made.is_dir() and acl.privacy_problems(made) == []
    with pytest.raises(StateDirRefused, match="parent .* does not exist"):
        init_state_dir(tmp_path / "unmounted-drive" / "web-console")
    assert not (tmp_path / "unmounted-drive").exists()


def test_a_file_in_place_of_the_directory_is_refused(tmp_path):
    f = tmp_path / "web-console"
    f.write_text("")
    with pytest.raises(StateDirRefused, match="not a directory"):
        open_state_dir(f, environ={})


@windows_only
def test_a_directory_that_inherits_shared_access_is_refused(tmp_path):
    """The real case: a folder made by hand under G:\\ComicAutomation inherits
    Authenticated Users: Modify. It must not start until made private."""
    plain = tmp_path / "web-console"
    plain.mkdir()
    with pytest.raises(StateDirRefused, match="not private to you.*--init-state-dir"):
        open_state_dir(plain, environ={})
    assert not (plain / "locks").exists()  # refused before writing anything
    init_state_dir(plain)                  # the documented repair
    # No example config: its \\tower root needs that name to resolve, which the
    # CI runner cannot do, and this test is about privacy, not containment.
    (plain / "console.toml").write_text("", encoding="utf-8")
    open_state_dir(plain, environ={}).close()


@windows_only
def test_sddl_aliases_resolve_to_full_sids():
    """The CI runner is the built-in Administrator, which SDDL writes as LA; a
    hand-kept alias table that missed it refused the operator's own folder."""
    assert acl.canonical_sid("SY") == acl.SYSTEM_SID
    assert acl.canonical_sid("BA") == acl.ADMINISTRATORS_SID
    la = acl.canonical_sid("LA")
    assert la.startswith("S-1-5-21-") and la.endswith("-500")
    me = acl.operator_sid()
    assert acl.canonical_sid(me) == me


@windows_only
def test_inheriting_is_refused_even_when_the_parent_is_private(tmp_path):
    """Isolates the protected-DACL check: every inherited entry is an allowed
    account, so 'inherits access' is the only problem. Inheritance means a later
    change to the parent's access would silently reach the secret files."""
    parent = tmp_path / "private-parent"
    parent.mkdir()
    acl.make_private(parent, directory=True)
    child = parent / "web-console"
    child.mkdir()
    assert acl.privacy_problems(child) == ["inherits access from its parent folder"]
    with pytest.raises(StateDirRefused, match="inherits access from its parent folder"):
        open_state_dir(child, environ={})


@windows_only
def test_an_extra_grant_on_a_private_directory_is_refused(state):
    subprocess.run(["icacls", str(state), "/grant", "*S-1-5-11:(OI)(CI)R"], check=True, capture_output=True)
    with pytest.raises(StateDirRefused, match="grants access to"):
        open_state_dir(state, environ={})


def test_first_open_copies_the_example_config_and_pins_identity(tmp_path, monkeypatch):
    """Also the one state-directory test that opens with the example's real
    network roots (\\\\tower, Z:), so their checks run as in production. Only
    the name lookup is replaced: "tower" resolves on OfficePC but not on the CI
    runner, where the console rightly refuses an unresolvable server."""
    real = sd._host_is_this_machine
    monkeypatch.setattr(sd, "_host_is_this_machine", lambda host: False if host.lower() == "tower" else real(host))
    state = private_dir(tmp_path / "web-console", config=None)
    opened = open_state_dir(state, environ={})
    try:
        assert (state / "console.toml").read_bytes() == sd.EXAMPLE_CONFIG.read_bytes()
        db = sqlite3.connect(state / "console.sqlite3")
        pinned = db.execute("SELECT value FROM console_meta WHERE key='state_dir_identity'").fetchone()[0]
        db.close()
        assert pinned == f"{opened.identity[0]}:{opened.identity[1]}"
        assert all(opened.identity)
    finally:
        opened.close()


def test_only_one_console_can_hold_the_directory(state):
    first = open_state_dir(state, environ={})
    try:
        with pytest.raises(StateDirRefused, match="already running"):
            open_state_dir(state, environ={})
    finally:
        first.close()
    open_state_dir(state, environ={}).close()  # released on close


def test_a_changed_identity_is_refused(state):
    open_state_dir(state, environ={}).close()
    db = sqlite3.connect(state / "console.sqlite3")
    with db:
        db.execute("UPDATE console_meta SET value='1:2' WHERE key='state_dir_identity'")
    db.close()
    with pytest.raises(StateDirRefused, match="identity changed"):
        open_state_dir(state, environ={})
    # The refusal closed its connection, so Windows lets the file go at once.
    (state / "console.sqlite3").unlink()


def test_a_refusal_after_locking_releases_the_lock(state):
    (state / "console.toml").write_text("[server]\nport = 1\n")
    with pytest.raises(StateDirRefused, match="console.toml is invalid"):
        open_state_dir(state, environ={})
    (state / "console.toml").write_text("")
    open_state_dir(state, environ={}).close()  # would say "already running" if the lock leaked


def test_zero_identity_is_refused(state, monkeypatch):
    real_stat = sd.os.stat

    class NoInode:
        """A real stat result with st_ino zeroed, as some filesystems report."""

        def __init__(self, st):
            self._st = st

        def __getattr__(self, name):
            return 0 if name == "st_ino" else getattr(self._st, name)

    def fake_stat(path, *a, **k):
        st = real_stat(path, *a, **k)
        return NoInode(st) if str(path) == str(state) else st

    monkeypatch.setattr(sd.os, "stat", fake_stat)
    with pytest.raises(StateDirRefused, match="no usable file identity"):
        open_state_dir(state, environ={})


def test_an_unwritable_directory_is_refused(state, monkeypatch):
    real_write = sd.Path.write_bytes

    def deny(self, data):
        if self.name.startswith(".write-probe-"):
            raise PermissionError("denied")
        return real_write(self, data)

    monkeypatch.setattr(sd.Path, "write_bytes", deny)
    with pytest.raises(StateDirRefused, match="not writable"):
        open_state_dir(state, environ={})


def test_a_lock_that_cannot_be_created_is_a_refusal_not_a_traceback(state, monkeypatch):
    def deny(self, *a, **k):
        raise PermissionError("read-only")

    monkeypatch.setattr(sd.Path, "mkdir", deny)
    with pytest.raises(StateDirRefused, match="Cannot create the console lock"):
        open_state_dir(state, environ={})


@pytest.mark.parametrize("role", ["library", "quarantine", "decensor_archive", "readiness_hold"])
def test_the_state_directory_may_not_sit_inside_a_configured_root(tmp_path, role):
    root = tmp_path / "comics"
    root.mkdir()
    state = private_dir(root / "web-console")
    _toml(state, f"[paths]\n{role} = ['{str(root).upper()}']\n")
    with pytest.raises(StateDirRefused, match=f"inside paths.{role}"):
        open_state_dir(state, environ={})


@windows_only
def test_a_junction_into_a_root_is_caught_on_the_resolved_path(tmp_path):
    import _winapi

    root = tmp_path / "library"
    root.mkdir()
    private_dir(root / "web-console")
    link = tmp_path / "elsewhere"
    _winapi.CreateJunction(str(root), str(link))  # no privilege needed, as in the planner tests
    _toml(root / "web-console", f"[paths]\nlibrary = ['{root}']\n")
    with pytest.raises(StateDirRefused, match="inside paths.library"):
        open_state_dir(link / "web-console", environ={})


def test_network_roots_on_another_server_are_never_resolved(state, monkeypatch):
    """Resolving a UNC root blocks for 20 s+ when the server is down; a root on
    another machine is compared by spelling only."""
    _toml(state, "[paths]\nlibrary = ['\\\\tower-is-offline\\media\\comics']\n")
    assert "\\\\tower-is-offline\\media" in (state / "console.toml").read_text()  # one UNC prefix, as written
    monkeypatch.setattr(sd, "_host_is_this_machine", lambda host: False)
    real = sd.os.path.realpath

    def guarded(p, *a, **k):
        assert not str(p).startswith("\\\\tower-is-offline"), "network root was resolved"
        return real(p, *a, **k)

    monkeypatch.setattr(sd.os.path, "realpath", guarded)
    open_state_dir(state, environ={}).close()


def test_a_state_directory_under_a_unc_root_is_still_caught_lexically():
    unc_root = "\\\\server\\share\\comics"
    hit = sd._containing_root(sd.Path(unc_root + "\\web-console"), [("paths.library", unc_root)])
    assert hit == ("paths.library", unc_root)


@pytest.mark.parametrize("which", ["lexical", "resolved"])
def test_a_state_directory_on_a_network_location_is_refused(state, monkeypatch, which):
    """Found in codex-lead's review: with a library root spelled Z:\\comics (a
    drive mapped to \\\\tower\\media), a state directory spelled
    \\\\tower\\media\\comics\\web-console slipped past the lexical-only
    comparison of network roots. A network state directory is refused outright;
    'resolved' covers a local-looking path that a junction leads onto a share."""
    real_realpath = sd.os.path.realpath
    if which == "lexical":
        monkeypatch.setattr(sd, "_is_network", lambda p: p == str(state))
    else:
        monkeypatch.setattr(sd.os.path, "realpath",
                            lambda p, *a, **k: "\\\\tower\\media\\x" if str(p) == str(state) else real_realpath(p, *a, **k))
    with pytest.raises(StateDirRefused, match="network location"):
        open_state_dir(state, environ={})
    assert not (state / "locks").exists()  # refused before writing anything


def _localhost_share_of(local: os.PathLike) -> str | None:
    """``\\\\localhost\\C$\\...`` for a local path, or None if the admin share is unavailable."""
    drive, rest = os.path.splitdrive(str(local))
    unc = "\\\\localhost\\" + drive.rstrip(":") + "$" + rest
    return unc if os.path.isdir(unc) else None


@windows_only
def test_a_local_state_dir_inside_a_library_given_as_a_localhost_share_is_refused(tmp_path):
    """codex-lead's R1 on #151: the library root is written as a share that
    exposes a local folder, and the state directory is written locally inside
    it. Both spellings have the same physical identity; the ledger must not be
    created inside the library."""
    library = tmp_path / "library"
    library.mkdir()
    unc = _localhost_share_of(library)
    if unc is None:
        pytest.skip("the C$ admin share is not available to this account")
    state = private_dir(library / "console-state")
    _toml(state, f"[paths]\nlibrary = ['{unc}']\n")
    with pytest.raises(StateDirRefused, match="inside paths.library"):
        open_state_dir(state, environ={})
    assert not (state / "console.sqlite3").exists()


@windows_only
def test_a_mapped_drive_onto_a_local_folder_is_checked_through_its_share(tmp_path, monkeypatch):
    """The mapped-drive form of R1: Q:\\ maps to a share on this machine. The
    drive letter itself need not be mapped where the console runs; the share is."""
    library = tmp_path / "library"
    library.mkdir()
    unc = _localhost_share_of(library)
    if unc is None:
        pytest.skip("the C$ admin share is not available to this account")
    state = private_dir(library / "console-state")
    _toml(state, "[paths]\nlibrary = ['Q:\\lib']\n")
    real_is_network = sd._is_network
    monkeypatch.setattr(sd, "_is_network", lambda p: p.startswith("Q:") or real_is_network(p))
    monkeypatch.setattr(sd, "_unc_of", lambda p: unc if p.startswith("Q:") else p)
    with pytest.raises(StateDirRefused, match="inside paths.library"):
        open_state_dir(state, environ={})


def test_a_share_on_another_machine_is_never_touched(state, monkeypatch):
    """Tower offline must not stall start-up: a root on another server is
    neither resolved nor stat'ed, since it cannot contain a local folder."""
    _toml(state, "[paths]\nlibrary = ['\\\\tower\\media\\comics']\n")
    monkeypatch.setattr(sd, "_host_is_this_machine", lambda host: False)

    def no_stat(p):
        assert "tower" not in str(p).lower(), "a remote share was stat'ed"
        return sd.__dict__["_real_identity"](p)

    monkeypatch.setitem(sd.__dict__, "_real_identity", sd._identity)
    monkeypatch.setattr(sd, "_identity", no_stat)
    open_state_dir(state, environ={}).close()


def test_a_share_whose_server_cannot_be_identified_is_refused(state):
    """Unknown is not the same as disjoint (codex-lead's R1 guidance)."""
    _toml(state, "[paths]\nlibrary = ['\\\\no-such-host.invalid\\share\\comics']\n")
    with pytest.raises(StateDirRefused, match="Cannot check whether the state directory is inside paths.library"):
        open_state_dir(state, environ={})
    assert not (state / "console.sqlite3").exists()


def test_a_timed_out_check_does_not_keep_a_refused_process_alive():
    """codex-lead's R4 on #151: a ThreadPoolExecutor worker is joined at
    interpreter exit, so a start-up refused on a timed-out lookup still hung
    until the blocked call returned. The worker must not hold the process."""
    import sys
    import time as _time

    code = (
        "import time\n"
        "from comic_automation.web import state_dir as sd\n"
        "sd.REMOTE_CHECK_TIMEOUT_SECONDS = 0.5\n"
        "try:\n"
        "    sd._bounded(time.sleep, 60)\n"
        "except TimeoutError:\n"
        "    print('timed out')\n"
    )
    started = _time.monotonic()
    out = subprocess.run([sys.executable, "-c", code], cwd=sd.REPO_ROOT, capture_output=True, text=True, timeout=60)
    elapsed = _time.monotonic() - started
    assert out.stdout.strip() == "timed out", out.stderr
    assert elapsed < 20, f"the process took {elapsed:.1f} s to exit; the blocked call kept it alive"


def test_a_stalled_own_address_lookup_is_bounded_too():
    """codex-lead's R4 follow-up: the lookup of this machine's own addresses ran
    unbounded before any other check. A stall must time out and let the
    refused process exit."""
    import sys
    import time as _time

    code = (
        "import socket, time\n"
        "from comic_automation.web import state_dir as sd\n"
        "sd.REMOTE_CHECK_TIMEOUT_SECONDS = 0.5\n"
        "socket.gethostbyname_ex = lambda name: time.sleep(60)\n"
        "try:\n"
        "    sd._local_addresses()\n"
        "except TimeoutError:\n"
        "    print('timed out')\n"
    )
    started = _time.monotonic()
    out = subprocess.run([sys.executable, "-c", code], cwd=sd.REPO_ROOT, capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "timed out", out.stderr
    assert _time.monotonic() - started < 20


def test_bounded_passes_results_and_errors_through():
    assert sd._bounded(lambda a, b: a + b, 2, 3) == 5
    with pytest.raises(FileNotFoundError):
        sd._bounded(os.stat, "Z:\\definitely\\not\\here\\" if os.name == "nt" else "/definitely/not/here")


def test_local_host_names_are_recognised_without_the_network():
    import socket

    for host in ("localhost", "127.0.0.1", socket.gethostname(), socket.gethostname().upper()):
        assert sd._host_is_this_machine(host), host


@windows_only
def test_a_file_inside_with_a_broader_grant_is_refused(state):
    """codex-lead's follow-up on #151: the directory being private does not stop
    an explicit grant on a file inside it."""
    open_state_dir(state, environ={}).close()
    subprocess.run(["icacls", str(state / "console.sqlite3"), "/grant", "*S-1-5-11:R"], check=True, capture_output=True)
    with pytest.raises(StateDirRefused, match="console.sqlite3 inside the state directory is not private"):
        open_state_dir(state, environ={})


def _fake_job_history(state, jobs):
    """Lay down the entries M3a leaves per job: jobs/<id>/command.json and
    locks/jobs/<id>.runner.lock, inheriting the home's private access."""
    (state / "locks" / "jobs").mkdir(parents=True, exist_ok=True)
    for n in range(jobs):
        job = state / "jobs" / f"01J{n:023d}"
        job.mkdir(parents=True)
        (job / "command.json").write_text("{}")
        (state / "locks" / "jobs" / f"{job.name}.runner.lock").write_text("")


def test_job_history_does_not_brick_or_slow_the_home(state, monkeypatch):
    """#153: the whole-tree scan refused every call and restart past ~664 jobs
    and grew slower with history. 1,000 jobs (3,000 entries) is past the old
    2,000-entry ceiling. Compare actual Python filesystem/privacy work, not
    scheduler-sensitive wall time, and forbid any history traversal or access.
    Fixed history containers themselves still need normal privacy checks."""
    import builtins
    import collections
    import io

    monkeypatch.setattr(sd, "watcher_watch_folder", lambda: None)
    open_state_dir(state, environ={}).close()
    (state / "jobs").mkdir(exist_ok=True)
    (state / "locks" / "jobs").mkdir(exist_ok=True)
    home = os.path.normcase(os.path.abspath(state))
    history = tuple(os.path.normcase(str(path)) for path in (state / "jobs", state / "locks" / "jobs"))

    def checked_open():
        calls = collections.Counter()
        def guarded(name, original, *, enumeration=False):
            def operation(path=".", *args, **kwargs):
                if not isinstance(path, int):
                    full = os.path.normcase(os.path.abspath(os.fsdecode(path)))
                    assert not any(full.startswith(root + os.sep) or (enumeration and full == root)
                                   for root in history), f"startup {name} accessed job history: {full}"
                    if full == home or full.startswith(home + os.sep):
                        calls[name] += 1
                return original(path, *args, **kwargs)
            return operation
        with monkeypatch.context() as check:
            for name in ("listdir", "scandir", "stat", "lstat", "open"):
                check.setattr(os, name, guarded(name, getattr(os, name),
                                                enumeration=name in ("listdir", "scandir")))
            check.setattr(builtins, "open", guarded("builtin-open", builtins.open))
            check.setattr(io, "open", guarded("io-open", io.open))
            check.setattr(acl, "privacy_problems", guarded("privacy", acl.privacy_problems))
            open_state_dir(state, environ={}).close()
        assert calls["privacy"] and calls["stat"], "startup checks were not exercised"
        return calls

    empty = checked_open()
    _fake_job_history(state, 1000)
    full = checked_open()
    assert full == empty, f"startup work grew with history: empty={empty}, full={full}"


@windows_only
def test_a_loosened_lock_file_is_still_refused(state):
    """The fixed scan still reaches inside locks/, which start-up trusts."""
    open_state_dir(state, environ={}).close()
    subprocess.run(["icacls", str(state / "locks" / "console.lock"), "/grant", "*S-1-5-11:R"],
                   check=True, capture_output=True)
    with pytest.raises(StateDirRefused, match="console.lock inside the state directory is not private"):
        open_state_dir(state, environ={})


@windows_only
def test_check_private_refuses_a_loosened_job_file(state):
    _fake_job_history(state, 1)
    job_file = next((state / "jobs").iterdir()) / "command.json"
    sd.check_private(state, [job_file])  # private by inheritance: fine
    subprocess.run(["icacls", str(job_file), "/grant", "*S-1-5-11:R"], check=True, capture_output=True)
    with pytest.raises(StateDirRefused, match="command.json inside the state directory is not private"):
        sd.check_private(state, [job_file])
    open_state_dir(state, environ={}).close()  # start-up does not rescan job history


def test_check_private_refuses_paths_outside_the_home(state, tmp_path):
    with pytest.raises(StateDirRefused, match="not inside the state directory"):
        sd.check_private(state, [tmp_path / "elsewhere.json"])
    sd.check_private(state, [state / "jobs" / "missing" / "command.json"])  # absent paths are skipped


@windows_only
def test_check_private_refuses_a_job_path_through_a_junction(state, tmp_path):
    """codex-lead's review of #154: jobs/<id> as a junction to a folder outside
    the home made check_private accept a file that is physically elsewhere."""
    import _winapi

    outside = tmp_path / "outside-job"
    outside.mkdir()
    (outside / "command.json").write_text("{}")
    (state / "jobs").mkdir()
    _winapi.CreateJunction(str(outside), str(state / "jobs" / "01JUNCTION"))
    with pytest.raises(StateDirRefused, match="link or junction"):
        sd.check_private(state, [state / "jobs" / "01JUNCTION" / "command.json"])


@windows_only
def test_a_junction_in_place_of_locks_is_refused_before_enumerating(state, tmp_path):
    import _winapi

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _winapi.CreateJunction(str(elsewhere), str(state / "locks"))
    listed = []
    real_iterdir = sd.Path.iterdir

    def recording(self):
        listed.append(os.path.normcase(str(self)))
        return real_iterdir(self)

    import unittest.mock

    with unittest.mock.patch.object(sd.Path, "iterdir", recording):
        with pytest.raises(StateDirRefused, match="link or junction"):
            open_state_dir(state, environ={})
    # Refused before following it: the junction's target was never listed.
    assert os.path.normcase(str(state / "locks")) not in listed


def test_the_entry_ceiling_stops_reading_at_the_first_entry_over(state, monkeypatch):
    """codex-lead: the bound was checked after the whole listing was read. A
    flood must be cut off while iterating, not held in memory first."""
    consumed = []
    real_iterdir = sd.Path.iterdir

    def flood(self):
        if self == state:
            for n in range(100_000):
                consumed.append(n)
                yield self / f"stray-{n}"
        else:
            yield from real_iterdir(self)

    monkeypatch.setattr(sd.Path, "iterdir", flood)
    with pytest.raises(StateDirRefused, match="top-level entries"):
        sd._fixed_entries(state)
    assert len(consumed) == sd.MAX_FIXED_ENTRIES + 1


def test_stray_top_level_clutter_has_its_own_ceiling(state):
    for n in range(sd.MAX_FIXED_ENTRIES + 1):
        (state / f"stray-{n}.txt").write_text("")
    with pytest.raises(StateDirRefused, match="top-level entries"):
        open_state_dir(state, environ={})


def test_is_network_recognises_unc_paths():
    assert sd._is_network("\\\\tower\\media\\comics")
    assert sd._is_network("//tower/media")
    assert not sd._is_network(r"C:\Users")


def test_the_state_directory_may_not_sit_inside_the_repository(monkeypatch, tmp_path):
    monkeypatch.setattr(sd, "REPO_ROOT", tmp_path)
    inner = private_dir(tmp_path / "state")
    with pytest.raises(StateDirRefused, match="inside the repository"):
        open_state_dir(inner, environ={})


def test_the_state_directory_may_not_sit_inside_the_watch_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(sd, "watcher_watch_folder", lambda: str(tmp_path))
    inner = private_dir(tmp_path / "state")
    with pytest.raises(StateDirRefused, match="inside the watcher's watch folder"):
        open_state_dir(inner, environ={})


def test_database_and_plan_roots_may_contain_it(tmp_path):
    state = private_dir(tmp_path / "web-console")
    _toml(state, f"[paths]\ndatabase = ['{tmp_path}']\nplan_import = ['{tmp_path}']\n")
    open_state_dir(state, environ={}).close()
