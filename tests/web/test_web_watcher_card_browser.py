"""Read-only watcher card in installed Edge, over a disposable real server.

Most tests answer GET /api/watcher with a route stub in the browser, so the
card's handling of the agreed DTO (comic #228, comment 7637006938) is pinned
without depending on any live watcher; those never reach the server's route.
The real-route tests run the server in-process against a temporary watch root
and a fixed process scan, through the real gates and the production observer
(merged in #236). The card has no control, so nothing here can start, stop or
admit anything.
"""
import functools
import json
import os
import threading

import pytest

from test_web_browser_smoke import browser, _login_url, STATUS_MARK  # noqa: F401
from test_web_server import _start, _wait_for_session, _reap
from web_support import private_dir

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

SERVER_WORK_MS = 30_000

UNAVAILABLE = {"state": "unknown", "owner": "unverified", "pid": None, "job_id": None,
               "display_command": None, "identity_key": None, "scan_ok": False,
               "observed_at": None, "observed_via": [], "cached": False, "age_ms": None,
               "reason": "observation_unavailable"}
RUNNING = {"state": "running", "owner": "external", "pid": 4242, "job_id": None,
           "display_command": None, "identity_key": "Global\\CBZWatcher-1-2", "scan_ok": True,
           "observed_at": "2026-12-11T22:30:00Z", "observed_via": ["watch_root", "mutex", "cim"],
           "cached": False, "age_ms": 1200, "reason": None}
STOPPED = dict(RUNNING, state="stopped", owner="none", pid=None, identity_key=None)


@pytest.fixture
def console(tmp_path):
    library = tmp_path / "Library"
    library.mkdir()
    root = private_dir(tmp_path / "console", config=f"[paths]\nlibrary = ['{library}']\n")
    process = _start(root)
    try:
        yield _wait_for_session(root, process)
    finally:
        _reap(process)


def _page(browser, session, replies):
    """Open the console with /api/watcher answered from *replies* in order.
    Each reply is a callable taking the route. Returns the page and a call log."""
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    calls = []

    def handle(route):
        calls.append(route.request.method)
        return replies.pop(0)(route)
    context.route("**/api/watcher", lambda route: handle(route))
    page = context.new_page()
    page.goto(_login_url(session))
    return page, calls


def _json(body, status=200):
    # Marked like the shared browser fixture's own stub, whose check requires
    # every status reply in an isolated test to carry the mark.
    return lambda route: route.fulfill(status=status, content_type="application/json",
                                       headers={STATUS_MARK: "1"}, body=json.dumps(body))


@pytest.fixture
def real_watcher_status():
    """Opts a test out of the shared browser fixture's status routing. Only the
    real-route tests use it: their server is in-process on a temporary root."""


def _settled(page):
    expect(page.locator("#watcher")).to_have_attribute("aria-busy", "false", timeout=SERVER_WORK_MS)
    expect(page.locator("#watcher-refresh")).to_be_enabled(timeout=SERVER_WORK_MS)


def test_a_running_answer_is_shown_verbatim_with_no_controls(console, browser):
    page, calls = _page(browser, console, [_json(RUNNING)])
    try:
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Running")
        facts = page.locator("#watcher-facts")
        expect(facts).to_contain_text("Started outside the console")
        expect(facts).to_contain_text("4242")
        expect(facts).to_contain_text("watch folder, instance lock, process list")
        expect(facts).not_to_contain_text("CBZWatcher")      # the mutex key is not displayed
        # A watcher started outside the console gets no Stop: the only visible
        # control is the manual check (Stop is covered in test_web_watcher_stop_browser).
        assert page.locator("#watcher button:visible").count() == 1
        assert calls == ["GET"]
    finally:
        page.context.close()


def test_the_unavailable_answer_reads_unknown_with_its_reason_as_text(console, browser):
    page, _ = _page(browser, console, [_json(dict(UNAVAILABLE, reason="<b>x</b>"))])
    try:
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Unknown")
        expect(page.locator("#watcher-facts")).to_contain_text("No completed check")
        expect(page.locator("#watcher-facts")).to_contain_text("<b>x</b>")
        assert page.locator("#watcher-facts b").count() == 0
    finally:
        page.context.close()


@pytest.mark.parametrize("bad", [
    {k: v for k, v in RUNNING.items() if k != "scan_ok"},     # a key missing
    dict(RUNNING, extra=True),                                # an unexpected key
    dict(RUNNING, state="alive"),                             # an unknown state
    dict(RUNNING, pid=0),
    dict(RUNNING, observed_via=["guess"]),
    dict(RUNNING, age_ms=None),                               # age without a time
    dict(RUNNING, display_command="python -m scripts.cbz_watcher"),
    [RUNNING],
])
def test_an_answer_that_is_not_the_agreed_shape_is_never_shown_as_current(console, browser, bad):
    page, _ = _page(browser, console, [_json(bad)])
    try:
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Unknown")
        expect(page.locator("#watcher-notice")).to_contain_text("wasn't understood")
        expect(page.locator("#watcher-facts")).to_be_empty()
    finally:
        page.context.close()


def test_a_failed_check_replaces_the_earlier_verdict_and_labels_it_history(console, browser):
    page, calls = _page(browser, console, [
        _json(STOPPED),
        _json({"error": "TOOL_UNAVAILABLE", "message": "Down for a moment."}, status=503),
    ])
    try:
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Stopped")
        page.click("#watcher-refresh")
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Unknown")
        expect(page.locator("#watcher-notice")).to_contain_text("Down for a moment.")
        expect(page.locator("#watcher-facts")).to_be_empty()
        expect(page.locator("#watcher-history")).to_contain_text("may be out of date")
        expect(page.locator("#watcher-history")).to_contain_text("Stopped")
        assert calls == ["GET", "GET"]
    finally:
        page.context.close()


@pytest.fixture
def wired(tmp_path):
    """The real server, in-process so its observer can be pointed at a
    temporary watch root. build_server's own wiring is what's under test, so
    the fixture never constructs an observer itself; a test only re-points the
    production instance's source and scanner (see _point_at)."""
    from comic_automation.web import server, state_dir as sd
    intake = tmp_path / "Intake"
    intake.mkdir()
    source = tmp_path / "cbz_watcher.py"
    source.write_text(f"WATCH_FOLDER = {str(intake)!r}\n", encoding="utf-8")
    library = tmp_path / "Library"
    library.mkdir()
    state = sd.open_state_dir(private_dir(tmp_path / "console",
                                          config=f"[paths]\nlibrary = ['{library}']\n"), environ={})
    http, app = server.build_server(state, 0)
    thread = threading.Thread(target=http.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
    thread.start()
    try:
        session = json.loads((state.path / "session.json").read_text(encoding="utf-8"))
        yield app, session, source
    finally:
        http.shutdown()
        http.server_close()
        state.close()


def _point_at(app, source, scan):
    """Keep the production WatcherObserver (worker, cache, deadline) and the
    production observe() with its real root reader, mutex probe and root
    recheck, all on the temporary root. Only the process scan is fixed, so the
    verdict doesn't depend on what runs on the host. The type check is the
    wiring witness: if build_server stops installing the observer, the route
    falls back to unknown() and this assertion fails first."""
    from comic_automation.web.watcher_observer import WatcherObserver, observe
    assert type(app.watcher) is WatcherObserver
    app.watcher.source = source
    app.watcher.operation = functools.partial(observe, scanner=lambda deadline, cancelled: scan)


REAL_ROUTE_CASES = [
    # scan evidence, card label, text the facts must show
    (("clear", None, None), "Stopped", None),
    (("definite", 4242, None), "Running", "4242"),
    (("suspicious", None, "scan_ambiguous"), "Can't confirm", "scan_ambiguous"),
    (("unknown", None, "scan_failed"), "Unknown", "scan_failed"),
]


@pytest.mark.skipif(os.name != "nt", reason="Windows mutex and root identity")
@pytest.mark.parametrize("scan,label,detail", REAL_ROUTE_CASES, ids=["stopped", "running", "unverified", "unknown"])
def test_the_card_reads_the_real_route_from_a_completed_observation(real_watcher_status, wired, browser,
                                                                     scan, label, detail):
    """No stub: GET /api/watcher goes through the real Host/session/browser-key
    gates to the production observer, which reads the temporary root, opens its
    (absent) mutex and rechecks the root. The answer must be a completed
    observation (all three sources, a timestamp, not cached), so the route's
    fallback unknown() can't pass, and the card must show the label watcher.js
    really uses for that state, including "Can't confirm" for unverified."""
    from comic_automation.web.watcher_process import ScanEvidence
    app, session, source = wired
    kind, pid, reason = scan
    _point_at(app, source, ScanEvidence(kind, pid=pid, reason=reason))
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    answers = []
    context.on("response", lambda r: answers.append(r) if r.url.endswith("/api/watcher") else None)
    page = context.new_page()
    try:
        page.goto(_login_url(session))
        _settled(page)
        assert [(r.request.method, r.status) for r in answers] == [("GET", 200)]
        dto = answers[0].json()
        assert dto["observed_via"] == ["watch_root", "mutex", "cim"]
        assert dto["observed_at"] and dto["cached"] is False and dto["age_ms"] == 0
        expect(page.locator("#watcher-state")).to_have_text(label)
        expect(page.locator("#watcher-notice")).not_to_contain_text("wasn't understood")
        facts = page.locator("#watcher-facts")
        expect(facts).to_contain_text("watch folder, instance lock, process list")
        if detail:
            expect(facts).to_contain_text(detail)
        # A second check inside the five-second cache is the observer's reuse.
        page.click("#watcher-refresh")
        _settled(page)
        assert len(answers) == 2 and answers[1].json()["cached"] is True
        expect(page.locator("#watcher-state")).to_have_text(label)
        expect(page.locator("#watcher-status")).to_contain_text("reused")
    finally:
        context.close()


def test_a_check_in_flight_is_labelled_and_cannot_overlap(console, browser):
    held = []
    page, calls = _page(browser, console, [_json(STOPPED), lambda route: held.append(route)])
    try:
        _settled(page)
        page.click("#watcher-refresh")
        expect(page.locator("#watcher")).to_have_attribute("aria-busy", "true")
        expect(page.locator("#watcher-refresh")).to_be_disabled()
        expect(page.locator("#watcher-status")).to_contain_text("from the last check")
        for _ in range(200):                      # the route handler runs asynchronously
            if held:
                break
            page.wait_for_timeout(50)
        # A second click while the first is in flight must not send a request.
        page.evaluate("document.getElementById('watcher-refresh').click()")
        page.wait_for_timeout(300)
        assert len(calls) == 2
        held[0].fulfill(status=200, content_type="application/json", headers={STATUS_MARK: "1"},
                        body=json.dumps(dict(RUNNING, cached=True)))
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Running")
        expect(page.locator("#watcher-status")).to_contain_text("reused")
        assert calls == ["GET", "GET"]
    finally:
        page.context.close()
