"""Read-only watcher card in installed Edge, over a disposable real server.

GET /api/watcher is always answered by a route stub here: the backend route is
codex-lead's M6a PR, and the card must render the agreed DTO (comic #228,
comment 7637006938) verbatim without depending on any live watcher. The card
has no control, so nothing here can start, stop or admit anything.
"""
import json

import pytest

from test_web_browser_smoke import browser, _login_url  # noqa: F401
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
    return lambda route: route.fulfill(status=status, content_type="application/json",
                                       body=json.dumps(body))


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
        # Read-only: the only control on the card is the manual check.
        assert page.locator("#watcher button").count() == 1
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


CARD_STATES = ("Running", "Stopped", "Unverified", "Unknown")


def test_the_card_reads_the_real_route_through_the_real_gates(console, browser):
    """No stub: the disposable server answers GET /api/watcher with its own
    WatcherObserver, behind the same Host/session/browser-key gates as every
    other API call. Which verdict comes back depends on the host (CI has no
    watcher), so this pins the integration rather than a state: the request
    is a 200 GET, and the card accepts the real DTO, so it never falls back to
    the "wasn't understood" or HTTP-error paths. A field-name drift between
    watcher_observer and watcher.js's strict 12-key check fails here."""
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    answers = []
    context.on("response", lambda r: answers.append((r.request.method, r.status))
               if r.url.endswith("/api/watcher") else None)
    page = context.new_page()
    try:
        page.goto(_login_url(console))
        _settled(page)
        state = page.locator("#watcher-state").inner_text()
        assert state in CARD_STATES
        expect(page.locator("#watcher-notice")).not_to_contain_text("wasn't understood")
        assert answers == [("GET", 200)]
        if state != "Unknown":
            # A definite verdict lists the sources it came from.
            expect(page.locator("#watcher-facts")).not_to_be_empty()
        page.click("#watcher-refresh")
        _settled(page)
        assert answers == [("GET", 200), ("GET", 200)]
        expect(page.locator("#watcher-notice")).not_to_contain_text("wasn't understood")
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
        held[0].fulfill(status=200, content_type="application/json",
                        body=json.dumps(dict(RUNNING, cached=True)))
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Running")
        expect(page.locator("#watcher-status")).to_contain_text("reused")
        assert calls == ["GET", "GET"]
    finally:
        page.context.close()
