"""Real loopback HTTP stream capacity, disconnect and shutdown ownership."""
from contextlib import contextmanager
import http.client
from http.client import RemoteDisconnected
import os
import socket
import struct
import threading
import time

import pytest

from comic_automation.web import server
from comic_automation.web.security import SESSION_TTL_SECONDS
from comic_automation.web.jobs.log_service import JobLogs
from comic_automation.web.jobs.stream_manager import Subscription
from test_web_log_service import service
from test_web_job_observations import active
from test_web_stream_routes import stream_app
from test_web_stream_manager import eventually
from web_support import login


@contextmanager
def serving(app, owner, monkeypatch):
    # The production heartbeat is 15s. A short fixture heartbeat exercises
    # the same failed-write/WSGI-finally path without a timing-only long test.
    receive = Subscription.receive
    monkeypatch.setattr(Subscription, "receive", lambda self: receive(self, .05))
    http = server._Server(("127.0.0.1", 0), server._Handler)
    http.set_app(app)
    app.port = http.server_address[1]
    http.supervisor = owner
    thread = threading.Thread(target=http.serve_forever, kwargs={"poll_interval": .01})
    thread.start()
    try:
        yield http
    finally:
        http.shutdown()
        http.server_close()
        thread.join(5)
        assert not thread.is_alive()


def request(app, auth, path):
    connection = http.client.HTTPConnection("127.0.0.1", app.port, timeout=5)
    try:
        connection.request("GET", path, headers={**auth, "Host": app.browser_host})
        return connection, connection.getresponse()
    except BaseException:
        connection.close()
        raise


def disconnect(connection, response):
    # An RST makes the next heartbeat write fail deterministically instead of
    # depending on how many FIN-buffered writes this Windows build accepts.
    if response.fp is not None:
        raw_socket = response.fp.raw._sock
        raw_socket.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                              struct.pack("HH" if os.name == "nt" else "ii", 1, 0))
    response.close()
    connection.close()


def test_eight_real_streams_leave_json_capacity_and_disconnects_release_readers(stream_app, service, monkeypatch):
    app, auth, owner = stream_app
    path = f"/api/jobs/{service[2]['job_id']}/stream"
    opened = []
    with serving(app, owner, monkeypatch):
        try:
            for _ in range(8):
                connection, response = request(app, auth, path)
                opened.append((connection, response))
                assert response.status == 200
                assert response.getheader("Content-Type") == "text/event-stream"
                assert response.getheader("Content-Length") is None
            connection, response = request(app, auth, "/api/jobs")
            try:
                assert response.status == 200
                assert b'"jobs"' in response.read()
            finally:
                response.close()
                connection.close()
            connection, response = request(app, auth, path)
            try:
                assert response.status == 429
                assert b'STREAM_LIMIT' in response.read()
            finally:
                response.close()
                connection.close()
        finally:
            for connection, response in opened:
                disconnect(connection, response)
        eventually(lambda: owner.streams.stats()["slots"] == 0)
        assert owner.streams.stats()["readers"] == 0


def test_real_server_shutdown_waits_for_a_settling_reader(stream_app, service, monkeypatch):
    # Admitted jobs publish synthetic state without opening a source. A live
    # writer is needed to prove retention while actual source I/O is settling.
    with active(service):
        _assert_settling_shutdown(stream_app, service, monkeypatch)


def _assert_settling_shutdown(stream_app, service, monkeypatch):
    app, auth, owner = stream_app
    entered, release, done, waiting = (threading.Event() for _ in range(4))
    original = JobLogs.read_page

    def paused(source, **options):
        entered.set()
        assert release.wait(5)
        return original(source, **options)

    monkeypatch.setattr(JobLogs, "read_page", paused)
    body = owner.subscribe_logs(service[2]["job_id"], session_valid=lambda: True)
    assert entered.wait(5)
    http = server._Server(("127.0.0.1", 0), server._Handler)
    http.supervisor = owner
    original_close = owner.close
    monkeypatch.setattr(owner, "close", lambda: original_close(0))
    original_wait = owner.streams.wait_closed

    def wait(*args, **kwargs):
        waiting.set()
        return original_wait(*args, **kwargs)

    monkeypatch.setattr(owner.streams, "wait_closed", wait)

    def close():
        http.server_close()
        done.set()

    thread = threading.Thread(target=close)
    thread.start()
    try:
        eventually(lambda: owner._stop.is_set())
        assert waiting.wait(2)
        assert not done.is_set()
        assert service[0]._lock is not None
    finally:
        release.set()
        thread.join(5)
        body.close()
        monkeypatch.setattr(owner, "close", original_close)
    assert done.is_set() and not thread.is_alive()
    assert owner.streams.stats()["slots"] == 0


def test_total_http_request_workers_are_bounded(stream_app, monkeypatch):
    app, auth, owner = stream_app
    sockets = []
    with serving(app, owner, monkeypatch) as http:
        try:
            for _ in range(server.MAX_REQUEST_THREADS):
                # An incomplete request occupies one socket writer/parser slot.
                sockets.append(socket.create_connection(("127.0.0.1", app.port), timeout=5))
            eventually(lambda: http._request_slots._value == 0)
            try:
                connection, response = request(app, auth, "/api/jobs")
            except (ConnectionResetError, ConnectionAbortedError, RemoteDisconnected):
                # Windows may discard a best-effort refusal when unread input
                # remains. It must still refuse without a seventeenth worker.
                pass
            else:
                try:
                    assert response.status == 503
                    assert b'REQUEST_LIMIT' in response.read()
                finally:
                    response.close()
                    connection.close()
            assert http._request_slots._value == 0
        finally:
            for stream in sockets:
                stream.close()
        eventually(lambda: http._request_slots._value == server.MAX_REQUEST_THREADS)


def test_unproved_http_thread_start_retains_its_capacity_reservation(monkeypatch):
    http = object.__new__(server._Server)
    http._request_slots = threading.BoundedSemaphore(server.MAX_REQUEST_THREADS)

    def failed_start(*args):
        raise RuntimeError("fixture interrupted thread birth")

    monkeypatch.setattr(server.ThreadingMixIn, "process_request", failed_start)
    with pytest.raises(RuntimeError, match="thread birth"):
        http.process_request(object(), ("127.0.0.1", 0))
    assert http._request_slots._value == server.MAX_REQUEST_THREADS - 1


def test_open_http_stream_emits_one_final_expiry_frame(stream_app, service, monkeypatch):
    app, _, owner = stream_app
    now = [10.0]
    app.secrets.monotonic = lambda: now[0]
    auth, _ = login(app)
    job_id = service[2]["job_id"]
    before = owner.store.get(job_id), owner.store.events(job_id)
    with serving(app, owner, monkeypatch):
        connection, response = request(app, auth, f"/api/jobs/{job_id}/stream")
        try:
            assert response.status == 200
            # The reader publishes asynchronously; this fixture's 50ms
            # heartbeat can legitimately arrive before its initial state.
            # Ignore only valid idle framing, with a whole-wait deadline.
            initial_deadline = time.monotonic() + 5
            while time.monotonic() < initial_deadline:
                line = response.readline(4097)
                if line in (b": heartbeat\n", b"\n"):
                    continue
                assert line == b"event: state\n"
                break
            else:
                pytest.fail("initial state did not arrive within five seconds")
            now[0] += SESSION_TTL_SECONDS
            # Heartbeats can keep read() alive forever if expiry regresses;
            # bound the whole receive, not just each socket read's idle time.
            deadline = time.monotonic() + 5
            chunks = []
            while time.monotonic() < deadline:
                line = response.readline(4097)
                if not line:
                    break
                assert len(line) <= 4096
                chunks.append(line)
                assert sum(map(len, chunks)) <= 65536
            else:
                pytest.fail("expired stream did not close within five seconds")
            tail = b"".join(chunks)
            assert tail.count(b'"code":"SESSION_EXPIRED"') == 1
            assert before == (owner.store.get(job_id), owner.store.events(job_id))
        finally:
            response.close()
            connection.close()
        eventually(lambda: owner.streams.stats()["slots"] == 0)
