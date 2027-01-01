"""M4c: mandatory admission binding, the tool routes and the §5.4 mapping, against a real JobStore."""
import os
import sys

import pytest

from comic_automation.web import state_dir as sd
from comic_automation.web.jobs.store import JobRefused, JobStore
from comic_automation.web.jobs.supervisor import SpawnUnconfirmed
from comic_automation.web.launch_registry import LaunchRegistry, exit_code_outcome, watcher_unknown
from web_support import HOST, PORT, call, login, make_app, post_headers, private_dir

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows launch semantics")


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "Library"
    (root / "Series").mkdir(parents=True)
    return root


@pytest.fixture
def registry(library):
    return LaunchRegistry({"library": (str(library),)}, sys.executable, operator="tester")


@pytest.fixture
def store(tmp_path, registry):
    """A real ledger whose only verifier is the production verify_admission."""
    state = sd.open_state_dir(private_dir(tmp_path / "state"), environ={})
    clock = [1000]
    s = JobStore(state, verifier=registry.verify_admission, watcher_observation=lambda: False,
                 clock_ms=lambda: clock[0])
    try:
        yield s
    finally:
        state.close()


def rows(store):
    with store._home(), __import__("comic_automation.database.dal", fromlist=["dal"]).connection_scope(
            store.database, readonly=True) as db:
        return db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]


def preview(registry, library, **params):
    return registry.preview({"tool": "maintenance", "params": {"root": str(library / "Series"), **params}})


def code(call_):
    with pytest.raises(JobRefused) as exc:
        call_()
    return str(exc.value)


# --- admission binding is mandatory at the service boundary, not only over HTTP --------------

def test_a_previewed_dry_run_is_admitted_with_exactly_the_previewed_seal(store, registry, library):
    p = preview(registry, library)
    row = store.admit({"tool": "maintenance", "params": {"root": str(library / "Series")},
                       "expect_seal_digest": p.seal_digest, "confirm_normal_run": False})
    assert row["seal_digest"] == p.seal_digest and rows(store) == 1


@pytest.mark.parametrize("change", [
    {"expect_seal_digest": None}, {"expect_seal_digest": ""}, {"expect_seal_digest": "ab" * 31},
    {"expect_seal_digest": "AB" * 32},                         # uppercase is not the store's digest
    {"confirm_normal_run": 1}, {"confirm_normal_run": "true"}, {"confirm_normal_run": None},
    {"drop": "expect_seal_digest"}, {"drop": "confirm_normal_run"}, {"extra": 1},
])
def test_direct_admission_without_canonical_binding_refuses_with_no_row(store, registry, library, change):
    p = preview(registry, library)
    request = {"tool": "maintenance", "params": {"root": str(library / "Series")},
               "expect_seal_digest": p.seal_digest, "confirm_normal_run": False}
    if "drop" in change:
        request.pop(change["drop"])
    else:
        request.update(change)
    assert code(lambda: store.admit(request)) == "INVALID_REQUEST"
    assert rows(store) == 0


def test_a_seal_that_changed_since_preview_refuses_as_stale_with_no_row(store, registry, library):
    p = preview(registry, library)
    request = {"tool": "maintenance", "params": {"root": str(library / "Series"), "workers": "4"},
               "expect_seal_digest": p.seal_digest, "confirm_normal_run": False}
    assert code(lambda: store.admit(request)) == "PREVIEW_STALE" and rows(store) == 0


def test_a_writing_run_needs_strict_confirmation(store, registry, library):
    p = preview(registry, library, dry_run=False)
    request = {"tool": "maintenance", "params": {"root": str(library / "Series"), "dry_run": False},
               "expect_seal_digest": p.seal_digest, "confirm_normal_run": False}
    assert code(lambda: store.admit(request)) == "CONFIRMATION_REQUIRED" and rows(store) == 0
    request["confirm_normal_run"] = True
    # Confirmed, it moves on to fresh watcher absence, which this store can't observe
    # (admission with a stopped watcher is in test_web_watcher_start_gates).
    assert code(lambda: store.admit(request)) == "WATCHER_RUNNING:observation_unavailable" and rows(store) == 0


def test_without_a_watcher_observer_a_confirmed_writing_run_is_still_refused(tmp_path, registry, library):
    # A real maintenance run needs fresh watcher absence (test_web_watcher_start_gates).
    # The legacy unknown observation no longer decides it, and never grants it.
    state = sd.open_state_dir(private_dir(tmp_path / "state2"), environ={})
    try:
        s = JobStore(state, verifier=registry.verify_admission, watcher_observation=watcher_unknown,
                     clock_ms=lambda: 1000)
        p = preview(registry, library, dry_run=False)
        assert code(lambda: s.admit({"tool": "maintenance",
                                     "params": {"root": str(library / "Series"), "dry_run": False},
                                     "expect_seal_digest": p.seal_digest, "confirm_normal_run": True})) \
            == "WATCHER_RUNNING:observation_unavailable"
        dry = preview(registry, library)
        assert s.admit({"tool": "maintenance", "params": {"root": str(library / "Series")},
                        "expect_seal_digest": dry.seal_digest, "confirm_normal_run": False})["readonly"] == 1
    finally:
        state.close()


def test_preview_display_quotes_the_whole_launch(registry, library):
    p = preview(registry, library)
    assert p.display.startswith(f'"{sys.executable}"' if " " in sys.executable else sys.executable)
    assert "-X utf8 -m scripts.cbz_workflows maintenance" in p.display and "--dry-run" in p.display


def test_the_recovery_outcome_mapper_matches_the_runner_spec():
    assert exit_code_outcome(0) == "succeeded" and exit_code_outcome(3) == "failed"


# --- routes ---------------------------------------------------------------------------------

class FakeJobs:
    """Stands in for the Supervisor: forwards to a real store's verifier, records submits."""

    def __init__(self, registry, outcome=None):
        self.registry, self.submitted, self.outcome = registry, [], outcome

    def submit(self, parameters):
        self.submitted.append(parameters)
        if self.outcome is not None:
            raise self.outcome
        request = self.registry.verify_admission(parameters)
        return {"job_id": "01JOB", "readonly": request.readonly}


@pytest.fixture
def web(tmp_path, registry):
    app = make_app(tmp_path)
    app.tools, app.jobs = registry, FakeJobs(registry)
    auth, csrf = login(app)
    return app, auth, csrf


def test_tool_routes_require_a_session_and_csrf(web, library):
    app, auth, csrf = web
    assert call(app, "GET", "/api/tools").status == 401
    body = {"params": {"root": str(library / "Series")}}
    assert call(app, "POST", "/api/tools/maintenance/preview", headers=auth, body=body).status == 403
    assert call(app, "POST", "/api/tools/maintenance/preview", headers=post_headers(auth, csrf),
                body={"params": {}, "argv": ["x"]}).status in (400, 422)


def test_list_and_detail(web):
    app, auth, _ = web
    tools = call(app, "GET", "/api/tools", headers=auth).json["tools"]
    # The reviewed launch paths are offered; the watcher uses dedicated routes.
    assert {t["id"]: (t["launchable"], t["previewable"]) for t in tools} == {
        "maintenance": (True, True), "tag_push": (True, True), "watcher": (True, True)}
    detail = call(app, "GET", "/api/tools/maintenance", headers=auth).json
    assert detail["defaults"]["dry_run"] is True and detail["schema"]["id"] == "maintenance"
    assert call(app, "GET", "/api/tools/nope", headers=auth).status == 404


def test_an_unwired_schema_is_not_offered_as_launchable(web, monkeypatch):
    from comic_automation.web.tool_schema import validate_tool
    app, auth, _ = web
    # A valid schema alone must not grant either generic or dedicated launch.
    raw = dict(app.tools.tools['maintenance'].raw, id='unwired', label='Unwired fixture')
    monkeypatch.setitem(app.tools.tools, 'unwired', validate_tool(raw))
    listed = {t['id']: t for t in call(app, 'GET', '/api/tools', headers=auth).json['tools']}
    detail = call(app, 'GET', '/api/tools/unwired', headers=auth).json['tool']
    assert listed['unwired'] == detail
    assert (detail['launchable'], detail['previewable']) == (False, False)


def test_watcher_preview_and_start_require_the_trusted_observer(web):
    # Both bounded paths need the server's observer, absent in this fixture.
    # Refuse before entering its maintenance-only fake supervisor.
    app, auth, csrf = web
    pv = call(app, "POST", "/api/tools/watcher/preview", headers=post_headers(auth, csrf), body={"params": {}})
    assert pv.status == 503 and pv.json["error"] == "TOOL_UNAVAILABLE"
    run = call(app, "POST", "/api/tools/watcher/runs", headers=post_headers(auth, csrf),
               body={"params": {}, "seal_digest": "0" * 64, "confirm_normal_run": True})
    assert run.status == 503 and run.json["error"] == "TOOL_UNAVAILABLE"
    assert app.jobs.submitted == []


def test_preview_then_run_admits_with_the_previewed_digest(web, library):
    app, auth, csrf = web
    params = {"root": str(library / "Series")}
    pv = call(app, "POST", "/api/tools/maintenance/preview", headers=post_headers(auth, csrf), body={"params": params})
    assert pv.status == 200 and pv.json["dry_run"] is True and pv.json["stop"]["mode"] == "none"
    assert app.jobs.submitted == []                                   # preview admits nothing
    run = call(app, "POST", "/api/tools/maintenance/runs", headers=post_headers(auth, csrf),
               body={"params": params, "seal_digest": pv.json["seal_digest"], "confirm_normal_run": False})
    assert run.status == 202 and run.json == {"job_id": "01JOB"}
    assert app.jobs.submitted[0]["expect_seal_digest"] == pv.json["seal_digest"]


def test_preview_places_a_path_refusal_beside_its_field(web, tmp_path):
    app, auth, csrf = web
    reply = call(app, "POST", "/api/tools/maintenance/preview", headers=post_headers(auth, csrf),
                 body={"params": {"root": str(tmp_path)}})
    assert reply.status == 422
    assert reply.json["details"]["errors"] == [{"key": "root", "code": "PATH_OUTSIDE_ROOTS:library"}]


@pytest.mark.parametrize("refusal, status, public", [
    (JobRefused("JOB_ACTIVE_OR_WATCHER_UNKNOWN"), 409, "INCOMPATIBLE"),
    (JobRefused("JOB_UNCERTAIN"), 409, "JOB_UNCERTAIN"),
    (JobRefused("PREVIEW_STALE"), 409, "PREVIEW_STALE"),
    (JobRefused("CONFIRMATION_REQUIRED"), 409, "CONFIRMATION_REQUIRED"),
    # Refused before admission (Supervisor.submit), so it must not be a 5xx,
    # which the tool page reads as "the job may have started".
    (JobRefused("DETACHED_RUNNER_PARENT_IN_JOB"), 409, "LAUNCH_ENVIRONMENT"),
    (JobRefused("SUPERVISOR_NOT_READY"), 503, "TOOL_UNAVAILABLE"),
])
def test_run_refusals_map_to_public_codes(web, library, refusal, status, public):
    app, auth, csrf = web
    app.jobs.outcome = refusal
    reply = call(app, "POST", "/api/tools/maintenance/runs", headers=post_headers(auth, csrf),
                 body={"params": {"root": str(library / "Series")}, "seal_digest": "0" * 64, "confirm_normal_run": False})
    assert (reply.status, reply.json["error"]) == (status, public)


def test_an_unconfirmed_spawn_still_returns_the_admitted_job(web, library):
    app, auth, csrf = web
    app.jobs.outcome = SpawnUnconfirmed("01ADMITTED")
    reply = call(app, "POST", "/api/tools/maintenance/runs", headers=post_headers(auth, csrf),
                 body={"params": {"root": str(library / "Series")}, "seal_digest": "0" * 64, "confirm_normal_run": False})
    assert reply.status == 202 and reply.json == {"job_id": "01ADMITTED", "spawn": "unconfirmed"}


@pytest.mark.parametrize("outcome", [None, SpawnUnconfirmed("01ADMITTED")])
def test_admitted_runs_return_a_valid_wsgi_status_line(web, library, outcome):
    # #224 connector P1: web_support.call accepts a bare "202"; the stdlib validator
    # (what a real WSGI server enforces) does not. Both 202 paths must pass it.
    import io
    import json
    from wsgiref.validate import validator
    app, auth, csrf = web
    app.jobs.outcome = outcome
    params = {"root": str(library / "Series")}
    pv = call(app, "POST", "/api/tools/maintenance/preview", headers=post_headers(auth, csrf), body={"params": params})
    body = json.dumps({"params": params, "seal_digest": pv.json["seal_digest"], "confirm_normal_run": False}).encode()
    environ = {"REQUEST_METHOD": "POST", "SCRIPT_NAME": "", "PATH_INFO": "/api/tools/maintenance/runs", "QUERY_STRING": "",
               "SERVER_NAME": "127.0.0.1", "SERVER_PORT": str(PORT), "SERVER_PROTOCOL": "HTTP/1.1",
               "wsgi.input": io.BytesIO(body), "wsgi.errors": io.StringIO(), "wsgi.version": (1, 0),
               "wsgi.multithread": False, "wsgi.multiprocess": False, "wsgi.run_once": False,
               "CONTENT_LENGTH": str(len(body)), "wsgi.url_scheme": "http", "HTTP_HOST": HOST}
    for name, value in post_headers(auth, csrf).items():
        key = name.upper().replace("-", "_")
        environ[key if key in ("CONTENT_TYPE", "CONTENT_LENGTH") else "HTTP_" + key] = value
    seen = {}
    result = validator(app)(environ, lambda status, headers, exc_info=None: seen.update(status=status) or (lambda b: None))
    try:
        b"".join(result)
    finally:
        result.close()
    assert seen["status"] == "202 Accepted"


@pytest.mark.parametrize("body", [{"params": {}}, {"params": {}, "seal_digest": "0" * 64},
                                  {"params": {}, "seal_digest": "0" * 64, "confirm_normal_run": False, "x": 1}])
def test_run_bodies_must_be_exact(web, body):
    app, auth, csrf = web
    reply = call(app, "POST", "/api/tools/maintenance/runs", headers=post_headers(auth, csrf), body=body)
    assert reply.status == 422 and app.jobs.submitted == []
