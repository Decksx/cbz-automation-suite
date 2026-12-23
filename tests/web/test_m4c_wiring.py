"""M4c §1 wiring: the real server, recovery with the production outcome mapper, and runner config drift."""
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from comic_automation.web import server
from comic_automation.web.config import load_console_config
from comic_automation.web.jobs import recovery as rc, runner as r
from comic_automation.web.jobs.launch_spec import reconstruct as runner_reconstruct
from comic_automation.web.jobs.store import JobRefused
from comic_automation.web.state_dir import STATE_DIR_ENV
from comic_automation.web.launch_registry import LaunchRegistry, exit_code_outcome, watcher_unknown
from comic_automation.web.registry_bindings import RegistryBindings
from comic_automation.web.watcher_observer import WatcherObserver
from test_web_job_store import ledger  # noqa: F401  (fixture)
from test_web_recovery import dead  # noqa: F401  (fixture)
from test_web_runner_receipts import finished, publish  # noqa: F401  (fixture)

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows launch semantics")


def test_the_real_server_wires_the_production_verifier_watcher_and_outcome_mapper(ledger):
    state, _, _ = ledger
    http, app = server.build_server(state, 0)
    try:
        verifier = app.jobs.store.verifier
        binding = getattr(verifier, '__self__', None)
        assert type(binding) is RegistryBindings
        assert verifier.__func__ is RegistryBindings.verify
        assert binding.registry is app.tools and binding.observer is app.watcher
        assert app.jobs.store.watcher_start_observer is app.watcher
        ownership = app.watcher.ownership
        assert ownership.commands.candidates is ownership.claims.candidates
        assert ownership.commands.candidates.home == state.path
        assert ownership.commands.candidates.identity == state.identity
        assert app.jobs.store.watcher_observation is watcher_unknown
        assert app.jobs.outcome_mapper is exit_code_outcome
    finally:
        http.server_close()


def test_the_production_mapper_imports_a_published_receipt_exactly_once(finished, dead):
    store, claim, _, _, _ = finished
    publish(finished)
    result = rc.reconcile(store, claim.job_id, claim.nonce, 3, outcome_mapper=exit_code_outcome)
    assert result["state"] == "succeeded" and result["exit_code"] == 0
    assert rc.reconcile(store, claim.job_id, claim.nonce, 3, outcome_mapper=exit_code_outcome) == result
    assert [e["event"] for e in store.events(claim.job_id)].count("recovered_receipt") == 1


def test_runner_main_reconstructs_with_the_production_registry(ledger, monkeypatch):
    state, store, _ = ledger
    seen = {}

    class Started:
        def run(self):
            return {"state": "succeeded"}

    def start(store_, job_id, nonce, *, registry=None, watcher_start_observer=None, **_):
        seen["registry"] = registry
        seen["observer"] = watcher_start_observer
        return Started()

    st = state.path.stat()
    monkeypatch.setenv(STATE_DIR_ENV, str(state.path))
    monkeypatch.setenv("CBZ_CONSOLE_STATE_IDENTITY", f"{st.st_dev}:{st.st_ino}")
    monkeypatch.setattr(r.Runner, "start", start)
    assert r.main(["0" * 26, "0" * 32]) == 0
    bound = seen["registry"]
    binding = getattr(bound, '__self__', None)
    assert type(binding) is RegistryBindings
    assert bound.__func__ is RegistryBindings.reconstruct
    assert type(binding.registry) is LaunchRegistry
    assert type(binding.observer) is WatcherObserver
    assert binding.observer is seen['observer']


def test_the_spawned_runner_environment_reconstructs_the_sealed_launch(tmp_path, monkeypatch):
    # #224 P1 (connector + Codex): the runner rebuilds the tool environment from the env that
    # Supervisor._spawn gives it. Capture that env without any process birth, then reconstruct.
    import types
    from comic_automation.web.jobs import supervisor as sv
    library = tmp_path / "Library"
    (library / "Series").mkdir(parents=True)
    monkeypatch.setenv("USERPROFILE", r"C:\Users\someone")
    monkeypatch.setenv("APPDATA", r"C:\Users\someone\AppData\Roaming")
    monkeypatch.setenv("PYTHONPATH", r"C:\evil")
    server_side = LaunchRegistry({"library": (str(library),)}, sys.executable, operator="t")
    command = admitted(server_side, library)
    captured = {}
    monkeypatch.setattr(sv.subprocess, "Popen", lambda *a, **k: captured.update(k["env"]) or object())
    fake = types.SimpleNamespace(store=types.SimpleNamespace(path=tmp_path, identity=(1, 2)))
    sv.Supervisor._spawn(fake, {"job_id": "0" * 26, "nonce": "0" * 32})
    assert "PYTHONPATH" not in captured and captured["USERPROFILE"] == r"C:\Users\someone"
    runner_side = LaunchRegistry({"library": (str(library),)}, sys.executable, environ=captured, operator="t")
    assert runner_reconstruct(command, runner_side.reconstruct).seal_document() == command["seal"]


# --- which console.toml edits refuse a claim (M4c §1, narrowed) --------------------------------

@pytest.fixture
def library(tmp_path):
    root = tmp_path / "Library"
    (root / "Series").mkdir(parents=True)
    return root


def admitted(reg, library):
    p = reg.preview({"tool": "maintenance", "params": {"root": str(library / "Series")}})
    q = p.request
    return {"tool_id": q.tool_id, "kind": q.kind, "readonly": q.readonly, "dry_run": q.dry_run,
            "effects": list(q.effects), "seal": dict(q.seal)}


def config(tmp_path, name, library, port=0, python=""):
    path = tmp_path / name
    path.write_text(f"[server]\nport = {port}\n[paths]\nlibrary = ['{library}']\n"
                    f"[python]\nexecutable = '{python}'\n", encoding="utf-8")
    return load_console_config(path, environ={})


def registry_for(cfg):
    return LaunchRegistry(cfg.paths, cfg.python_executable, operator="t")


def test_a_port_only_edit_leaves_the_claim_valid(tmp_path, library):
    command = admitted(registry_for(config(tmp_path, "a.toml", library)), library)
    edited = registry_for(config(tmp_path, "b.toml", library, port=8123))
    assert runner_reconstruct(command, edited.reconstruct).seal_document() == command["seal"]


def test_a_changed_interpreter_refuses_the_claim(tmp_path, library):
    command = admitted(registry_for(config(tmp_path, "a.toml", library)), library)
    other = tmp_path / "py" / "python.exe"
    other.parent.mkdir()
    shutil.copyfile(sys.executable, other)            # hashed only, never run
    edited = registry_for(config(tmp_path, "b.toml", library, python=str(other)))
    with pytest.raises(JobRefused, match="RECONSTRUCTED_LAUNCH_CHANGED"):
        runner_reconstruct(command, edited.reconstruct)


def test_a_root_removed_from_paths_refuses_the_claim(tmp_path, library):
    command = admitted(registry_for(config(tmp_path, "a.toml", library)), library)
    elsewhere = tmp_path / "Elsewhere"
    elsewhere.mkdir()
    edited = registry_for(config(tmp_path, "b.toml", elsewhere))
    with pytest.raises(JobRefused, match="PATH_OUTSIDE_ROOTS:library"):
        runner_reconstruct(command, edited.reconstruct)


def test_inside_a_job_object_a_real_run_is_refused_before_admission(tmp_path):
    """The complement of test_m4c_acceptance (which skips here): where a detached
    runner can't be born, the real server and supervisor answer /runs with 409
    LAUNCH_ENVIRONMENT and admit nothing. Until 2026-12-11 this was a generic 503,
    which the tool page must read as "the job may have started"."""
    from comic_automation.web import state_dir as sd
    from comic_automation.web.jobs.supervisor import parent_job_membership
    from web_support import LABEL, PORT, call, login, post_headers, private_dir
    if not parent_job_membership():
        pytest.skip("only meaningful inside an inheriting Job Object; outside it, run test_m4c_acceptance")
    library = tmp_path / "Library"
    (library / "Series").mkdir(parents=True)
    home = private_dir(tmp_path / "state", config=f"[paths]\nlibrary = ['{library}']\n")
    state = sd.open_state_dir(home, environ={})
    http, app = server.build_server(state, 0)
    # The in-process client speaks to web_support's fixed host; a real server
    # has an ephemeral port and a fresh browser label. Requests never use the socket.
    app.port, app.origin_label = PORT, LABEL
    try:
        auth, csrf = login(app)
        params = {"root": str(library / "Series")}
        pv = call(app, "POST", "/api/tools/maintenance/preview", headers=post_headers(auth, csrf), body={"params": params})
        assert pv.status == 200, pv.body
        run = call(app, "POST", "/api/tools/maintenance/runs", headers=post_headers(auth, csrf),
                   body={"params": params, "seal_digest": pv.json["seal_digest"], "confirm_normal_run": False})
        assert (run.status, run.json["error"]) == (409, "LAUNCH_ENVIRONMENT"), run.body
        assert call(app, "GET", "/api/jobs", headers=auth).json["jobs"] == []
    finally:
        http.server_close()
        state.close()
