"""Protected HTTP adapters with real shared readers and private fixture ledgers."""
import io

import pytest

from comic_automation.web.jobs.supervisor import Supervisor
from comic_automation.web.security import SESSION_TTL_SECONDS
from test_web_log_service import service
from test_web_job_observations import active, ONE
from test_web_stream_manager import eventually
from web_support import HOST, call, login, make_app


@pytest.fixture
def stream_app(service, tmp_path):
    state = service[0]
    owner = Supervisor(state)
    owner.streams.initialize()
    app = make_app(tmp_path)
    app.jobs = owner
    auth, _ = login(app)
    try:
        yield app, auth, owner
    finally:
        assert owner.close(5)
        owner.wait_closed()


def open_stream(app, auth, job_id, *, method="GET", cursor=None, query="", start=None):
    env = dict(REQUEST_METHOD=method, PATH_INFO=f"/api/jobs/{job_id}/stream",
               QUERY_STRING=query, HTTP_HOST=HOST, **{"wsgi.input": io.BytesIO()})
    for key, value in auth.items():
        env["HTTP_" + key.upper().replace("-", "_")] = value
    if cursor is not None:
        env["HTTP_LAST_EVENT_ID"] = cursor
    captured = {}

    def headers(status, values):
        captured.update(status=int(status.split()[0]), headers=dict(values))
        if start:
            start()

    result = app(env, headers)
    return result, captured


def test_auth_host_head_and_invalid_cursors_do_not_open_streams(stream_app, service):
    app, auth, owner = stream_app
    job_id = service[2]["job_id"]
    path = f"/api/jobs/{job_id}/stream"
    assert call(app, "GET", path).status == 401
    assert call(app, "GET", path, headers=auth, host="evil.example").status == 421
    assert call(app, "HEAD", path, headers=auth).status == 200
    for cursor in ("", "01", "-1", "true", "1,2", str(2**63)):
        response = call(app, "GET", path, headers={**auth, "Last-Event-ID": cursor})
        assert response.status == 400
    assert call(app, "GET", path + "?cursor=0", headers=auth).status == 400
    assert owner.streams.stats()["slots"] == 0
    assert owner.streams.stats()["polls"] == 0


def test_stream_owns_close_before_iteration_and_rechecks_real_session_expiry(stream_app, service):
    app, auth, owner = stream_app
    now = [10.0]
    app.secrets.monotonic = lambda: now[0]
    auth, _ = login(app)
    body, reply = open_stream(app, auth, service[2]["job_id"])
    try:
        assert reply["status"] == 200
        assert reply["headers"]["Content-Type"] == "text/event-stream"
        assert "Content-Length" not in reply["headers"]
        assert next(body).startswith(b"event: state")
        now[0] += SESSION_TTL_SECONDS
        # Progress/status frames are buffered, but expired auth cannot deliver them.
        expired = next(body)
        assert b'"code":"SESSION_EXPIRED"' in expired and b"id:" not in expired
        with pytest.raises(StopIteration):
            next(body)
        eventually(lambda: owner.streams.stats()["slots"] == 0)
        assert call(app, "GET", "/api/session", headers=auth).json["error"] == "SESSION_EXPIRED"
    finally:
        body.close()


def test_ninth_stream_is_429_before_job_reads_and_json_still_works(stream_app, service, monkeypatch):
    app, auth, owner = stream_app
    job_id = service[2]["job_id"]
    opened = [open_stream(app, auth, job_id)[0] for _ in range(8)]
    try:
        monkeypatch.setattr(owner.streams.store, "get", lambda *_: pytest.fail("ninth stream did ledger I/O"))
        response = call(app, "GET", f"/api/jobs/{job_id}/stream", headers=auth)
        assert response.status == 429 and response.json["error"] == "STREAM_LIMIT"
        assert call(app, "GET", "/api/jobs", headers=auth).status == 200
    finally:
        for body in opened:
            body.close()
    eventually(lambda: owner.streams.stats()["slots"] == 0)


def test_header_failure_releases_the_actual_subscription(stream_app, service):
    app, auth, owner = stream_app

    def fail():
        raise OSError("fixture header error")

    with pytest.raises(OSError, match="header error"):
        open_stream(app, auth, service[2]["job_id"], start=fail)
    eventually(lambda: owner.streams.stats()["slots"] == 0)


def test_head_never_calls_the_subscription_opener(stream_app, service, monkeypatch):
    app, auth, owner = stream_app
    monkeypatch.setattr(owner, "subscribe_logs", lambda *a, **k: pytest.fail("HEAD opened a subscription"))
    assert call(app, "HEAD", f"/api/jobs/{service[2]['job_id']}/stream", headers=auth).status == 200


def test_supervisor_shutdown_closes_an_unstarted_response(stream_app, service):
    app, auth, owner = stream_app
    body, _ = open_stream(app, auth, service[2]["job_id"])
    assert owner.close(5)
    with pytest.raises(StopIteration):
        next(body)
    body.close()
    assert owner.streams.stats()["slots"] == 0


def test_expiry_only_ends_browser_access_to_a_running_job(stream_app, service):
    app, _, owner = stream_app
    now = [10.0]
    app.secrets.monotonic = lambda: now[0]
    auth, _ = login(app)
    job_id = service[2]["job_id"]
    with active(service) as (disk, _, _):
        before = owner.store.get(job_id), owner.store.events(job_id)
        body, _ = open_stream(app, auth, job_id)
        try:
            next(body)
            now[0] += SESSION_TTL_SECONDS
            assert b'"code":"SESSION_EXPIRED"' in next(body)
            with pytest.raises(StopIteration):
                next(body)
            eventually(lambda: owner.streams.stats()["slots"] == 0)
            assert before == (owner.store.get(job_id), owner.store.events(job_id))
            assert not (owner.store.path / "jobs" / job_id / "stop.request").exists()
            disk.append(0, ONE)  # Browser expiry has not closed the producer.
        finally:
            body.close()
