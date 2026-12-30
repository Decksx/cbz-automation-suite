"""Watcher card Stop button in installed Edge, over a disposable real server.

GET /api/watcher, GET /api/jobs/<id> and POST /api/watcher/stop are answered by
route stubs in the browser, so these pin the card's behaviour against the
agreed shape (hive #9050/#9053: the stop route takes {job_id, nonce,
state_version} and returns {job}; refusals are 409, a stale version is STALE)
without a live watcher. Nothing here reaches a real watcher or library.
"""
import json
import time

import pytest

from test_web_browser_smoke import browser, _login_url, STATUS_MARK  # noqa: F401
from test_web_watcher_card_browser import console, RUNNING, STOPPED, UNAVAILABLE  # noqa: F401

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

WAIT_MS = 30_000
JOB_ID = "01MB2HWKXNBYQBWDFBWDVXRTG5"
MINE = dict(RUNNING, owner="console", job_id=JOB_ID)
JOB = {"job_id": JOB_ID, "admission_seq": "7", "nonce": "4df6a79f0666fa5f1dfa57ebf46d55dc",
       "state_version": 4, "tool_id": "watcher", "kind": "service", "readonly": False,
       "dry_run": False, "state": "running", "admitted_ms": 1, "updated_ms": 2,
       "exit_code": None, "outcome": None, "stop_requested_ms": None}


def _reply(body, status=200):
    return {"status": status, "body": body}


HOLD = "HOLD"   # a reply placeholder: the request waits in *held* until a test fulfils it


def _page(browser, session, script, held=None):
    """Open the console with each stubbed route answered from *script*.

    script maps (method, path suffix) to a list of replies, used in order; the
    last one repeats, so a polling card keeps getting a stable answer. A HOLD
    reply parks the route in *held* instead. Returns the page and the log of
    (method, suffix, request JSON) actually received."""
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    calls = []

    def handler(suffix):
        def handle(route):
            method = route.request.method
            body = route.request.post_data
            calls.append((method, suffix, json.loads(body) if body else None))
            queue = script.get((method, suffix))
            if not queue:
                return route.continue_()
            reply = queue.pop(0) if len(queue) > 1 else queue[0]
            if reply == HOLD:
                held.append(route)
                return None
            return route.fulfill(status=reply["status"], content_type="application/json",
                                 headers={STATUS_MARK: "1"}, body=json.dumps(reply["body"]))
        return handle
    context.route("**/api/watcher", handler("/api/watcher"))
    context.route("**/api/watcher/stop", handler("/api/watcher/stop"))
    context.route("**/api/watcher/force-stop", handler("/api/watcher/force-stop"))
    context.route(f"**/api/jobs/{JOB_ID}", handler("/api/jobs/id"))
    page = context.new_page()
    page.goto(_login_url(session))
    return page, calls


def _settled(page):
    expect(page.locator("#watcher")).to_have_attribute("aria-busy", "false", timeout=WAIT_MS)
    expect(page.locator("#watcher-refresh")).to_be_enabled(timeout=WAIT_MS)


def _detail(job):
    return _reply({"job": job, "events": [], "next_event": None})


def test_stop_is_offered_for_the_consoles_own_watcher_and_sends_its_job_identity(console, browser):
    """The whole everyday path: Running with Stop, click, Stopping, then Stopped."""
    asked = dict(JOB, state_version=5, stop_requested_ms=int(time.time() * 1000))
    page, calls = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(MINE), _reply(MINE), _reply(STOPPED)],
        ("GET", "/api/jobs/id"): [_detail(JOB), _detail(asked)],
        ("POST", "/api/watcher/stop"): [_reply({"job": asked})],
    })
    try:
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Running")
        stop = page.locator("#watcher-stop")
        expect(stop).to_be_visible()
        stop.click()
        expect(page.locator("#watcher-state")).to_have_text("Stopping", timeout=WAIT_MS)
        expect(page.locator("#watcher-stop-note")).to_contain_text("finishes the file it's working on")
        expect(stop).to_be_hidden()
        posts = [c for c in calls if c[0] == "POST"]
        assert posts == [("POST", "/api/watcher/stop",
                          {"job_id": JOB_ID, "nonce": JOB["nonce"], "state_version": 4})]
        # No click needed: the card keeps checking while a stop is pending.
        expect(page.locator("#watcher-state")).to_have_text("Stopped", timeout=WAIT_MS)
        expect(page.locator("#watcher-stop-note")).to_be_hidden()
        expect(stop).to_be_hidden()
    finally:
        page.context.close()


def test_a_watcher_started_elsewhere_gets_no_stop_and_no_job_read(console, browser):
    page, calls = _page(browser, console, {("GET", "/api/watcher"): [_reply(RUNNING)]})
    try:
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Running")
        expect(page.locator("#watcher-stop")).to_be_hidden()
        assert all(c[1] == "/api/watcher" for c in calls)
    finally:
        page.context.close()


@pytest.mark.parametrize("error,status,text", [
    # #313 sends the bare code as the message; the card shows a sentence instead.
    ({"error": "WATCHER_GRACEFUL_STOP_REQUIRED", "message": "WATCHER_GRACEFUL_STOP_REQUIRED"}, 409,
     "can't be stopped from the console: it was started before graceful Stop was switched on."),
    ({"error": "SOME_NEW_CODE", "message": "SOME_NEW_CODE"}, 409,
     "can't be stopped from the console: SOME_NEW_CODE"),
    ({"error": "STALE", "message": "Version moved."}, 409, "status changed while you clicked"),
    ({"error": "INTERNAL", "message": "Disk unhappy."}, 500, "Couldn't ask the watcher to stop: Disk unhappy."),
])
def test_a_refused_stop_says_why_and_leaves_the_watcher_shown_running(console, browser, error, status, text):
    page, _ = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(MINE)],
        ("GET", "/api/jobs/id"): [_detail(JOB)],
        ("POST", "/api/watcher/stop"): [_reply(error, status)],
    })
    try:
        _settled(page)
        page.click("#watcher-stop")
        expect(page.locator("#watcher-stop-error")).to_contain_text(text, timeout=WAIT_MS)
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Running")
        expect(page.locator("#watcher-stop")).to_be_visible()
        expect(page.locator("#watcher-stop")).to_be_enabled()
    finally:
        page.context.close()


def test_stopping_survives_a_reload_and_says_when_it_is_slow(console, browser):
    """Stopping comes from the job row, not page memory, and a long wait is
    explained rather than left looking stuck."""
    two_minutes_ago = int(time.time() * 1000) - 120_000
    page, calls = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(MINE)],
        ("GET", "/api/jobs/id"): [_detail(dict(JOB, stop_requested_ms=two_minutes_ago))],
    })
    try:
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Stopping")
        expect(page.locator("#watcher-stop-note")).to_contain_text("taking longer than usual")
        expect(page.locator("#watcher-stop")).to_be_hidden()
        first = sum(c[1] == "/api/watcher" for c in calls)
        page.wait_for_timeout(4000)
        assert sum(c[1] == "/api/watcher" for c in calls) > first
    finally:
        page.context.close()


def test_a_failed_check_mid_stop_keeps_checking(console, browser):
    asked = dict(JOB, stop_requested_ms=int(time.time() * 1000))
    page, _ = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(MINE), _reply({"error": "TOOL_UNAVAILABLE", "message": "Blip."}, 503),
                                  _reply(STOPPED)],
        ("GET", "/api/jobs/id"): [_detail(asked)],
    })
    try:
        expect(page.locator("#watcher-state")).to_have_text("Stopping", timeout=WAIT_MS)
        expect(page.locator("#watcher-state")).to_have_text("Unknown", timeout=WAIT_MS)
        expect(page.locator("#watcher-state")).to_have_text("Stopped", timeout=WAIT_MS)
    finally:
        page.context.close()


def test_a_failed_job_read_mid_stop_stays_stopping_and_keeps_checking(console, browser):
    """Codex's #314 repro: a 503 on the job read after clicking Stop must not
    reset the card to Running or end the polling before the watcher stops."""
    asked = dict(JOB, state_version=5, stop_requested_ms=int(time.time() * 1000))
    page, calls = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(MINE), _reply(MINE), _reply(MINE), _reply(STOPPED)],
        ("GET", "/api/jobs/id"): [_detail(JOB), _reply({"error": "JOB_ACTION_UNAVAILABLE", "message": "Busy."}, 503)],
        ("POST", "/api/watcher/stop"): [_reply({"job": asked})],
    })
    try:
        _settled(page)
        page.click("#watcher-stop")
        expect(page.locator("#watcher-state")).to_have_text("Stopping", timeout=WAIT_MS)
        expect(page.locator("#watcher-stop")).to_be_hidden()
        expect(page.locator("#watcher-state")).to_have_text("Stopped", timeout=WAIT_MS)
        assert sum(c[1] == "/api/jobs/id" for c in calls) >= 3   # the failed read was retried
    finally:
        page.context.close()


def test_a_finished_job_behind_a_cached_running_answer_keeps_checking(console, browser):
    """Connector P2 on #314: the job can close before the five-second watcher
    cache expires. The card must stay on Stopping and keep polling until the
    watcher itself reads Stopped, not settle on a stale Running."""
    asked = dict(JOB, state_version=5, stop_requested_ms=int(time.time() * 1000))
    ended = dict(asked, state="succeeded", state_version=6, outcome="succeeded", exit_code=0)
    page, _ = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(MINE), _reply(dict(MINE, cached=True)),
                                  _reply(dict(MINE, cached=True)), _reply(STOPPED)],
        ("GET", "/api/jobs/id"): [_detail(JOB), _detail(ended)],
        ("POST", "/api/watcher/stop"): [_reply({"job": asked})],
    })
    try:
        _settled(page)
        page.click("#watcher-stop")
        expect(page.locator("#watcher-state")).to_have_text("Stopping", timeout=WAIT_MS)
        expect(page.locator("#watcher-stop")).to_be_hidden()
        expect(page.locator("#watcher-state")).to_have_text("Stopped", timeout=WAIT_MS)
    finally:
        page.context.close()


def test_a_nondefinitive_answer_mid_stop_keeps_checking(console, browser):
    """Connector P2 on bf8dc8b: a busy or timed-out observer answers 200 with
    unknown/unverified and no job id. That must not drop the pending stop or
    end the polling before the watcher reads Stopped."""
    asked = dict(JOB, state_version=5, stop_requested_ms=int(time.time() * 1000))
    page, _ = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(MINE), _reply(MINE), _reply(UNAVAILABLE), _reply(STOPPED)],
        ("GET", "/api/jobs/id"): [_detail(JOB), _detail(asked)],
        ("POST", "/api/watcher/stop"): [_reply({"job": asked})],
    })
    try:
        _settled(page)
        page.click("#watcher-stop")
        expect(page.locator("#watcher-state")).to_have_text("Stopping", timeout=WAIT_MS)
        expect(page.locator("#watcher-state")).to_have_text("Stopped", timeout=WAIT_MS)
    finally:
        page.context.close()


def test_a_failed_first_check_right_after_stop_keeps_checking(console, browser):
    """Connector P2 on ae5b03e: the Stop POST succeeds but the check right
    after it fails. The card must still retry and reach Stopped unprompted."""
    asked = dict(JOB, state_version=5, stop_requested_ms=int(time.time() * 1000))
    page, _ = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(MINE), _reply({"error": "TOOL_UNAVAILABLE", "message": "Blip."}, 503),
                                  _reply(STOPPED)],
        ("GET", "/api/jobs/id"): [_detail(JOB)],
        ("POST", "/api/watcher/stop"): [_reply({"job": asked})],
    })
    try:
        _settled(page)
        page.click("#watcher-stop")
        expect(page.locator("#watcher-state")).to_have_text("Stopped", timeout=WAIT_MS)
    finally:
        page.context.close()


def test_a_pending_job_that_turns_uncertain_reaches_recheck(console, browser):
    """Connector P2 on 5e76e61: once the runner is gone, the watcher answer
    reads unverified with no job id. The pending job is re-read by its own id,
    so its move to uncertain ends Stopping and offers Re-check."""
    asked = dict(JOB, state_version=5, stop_requested_ms=int(time.time() * 1000))
    lost_owner = dict(MINE, state="unverified", owner="unverified", job_id=None, pid=None)
    page, calls = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(MINE), _reply(MINE), _reply(lost_owner)],
        ("GET", "/api/jobs/id"): [_detail(JOB), _detail(asked), _detail(dict(asked, state="uncertain"))],
        ("POST", "/api/watcher/stop"): [_reply({"job": asked})],
    })
    try:
        _settled(page)
        page.click("#watcher-stop")
        expect(page.locator("#watcher-state")).to_have_text("Stopping", timeout=WAIT_MS)
        expect(page.locator("#watcher-stop-note")).to_contain_text("use Re-check to clear it", timeout=WAIT_MS)
        expect(page.locator("#watcher-state")).to_have_text("Can't confirm")
    finally:
        page.context.close()


def test_a_stale_check_finishing_after_stop_cannot_undo_it(console, browser):
    """Connector P2 on d2835fb: Check now, then Stop while that check's job read
    is still out. The late read predates the stop; letting it overwrite the
    pending job would drop the stop at the next unknown answer and end polling."""
    asked = dict(JOB, state_version=5, stop_requested_ms=int(time.time() * 1000))
    held = []
    page, _ = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(MINE), _reply(MINE), _reply(UNAVAILABLE), _reply(UNAVAILABLE),
                                  _reply(STOPPED)],
        ("GET", "/api/jobs/id"): [_detail(JOB), HOLD, _detail(asked)],
        ("POST", "/api/watcher/stop"): [_reply({"job": asked})],
    }, held)
    try:
        _settled(page)
        page.click("#watcher-refresh")
        for _ in range(200):                       # the route handler runs asynchronously
            if held:
                break
            page.wait_for_timeout(50)
        assert held, "the Check now job read never arrived"
        page.click("#watcher-stop")
        expect(page.locator("#watcher-state")).to_have_text("Stopping", timeout=WAIT_MS)
        held[0].fulfill(status=200, content_type="application/json", headers={STATUS_MARK: "1"},
                        body=json.dumps({"job": JOB, "events": [], "next_event": None}))
        expect(page.locator("#watcher-state")).to_have_text("Stopped", timeout=WAIT_MS)
    finally:
        page.context.close()


def test_an_unconfirmed_job_points_to_recheck_instead_of_offering_stop(console, browser):
    page, calls = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(dict(MINE, state="unverified", pid=None))],
        ("GET", "/api/jobs/id"): [_detail(dict(JOB, state="uncertain"))],
    })
    try:
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Can't confirm")
        note = page.locator("#watcher-stop-note")
        expect(note).to_contain_text("use Re-check to clear it")
        expect(page.locator("#watcher-stop")).to_be_hidden()
        # The Jobs card loads after the watcher check; on a slow CI runner an
        # early click lands before openJob exists and the list then overwrites
        # the status (both events failed on afe501f). Wait for it first.
        expect(page.locator("#jobs-status")).to_contain_text("jobs, newest first", timeout=WAIT_MS)
        note.get_by_role("button", name="Open job").click()
        expect(page.locator("#jobs-status")).to_contain_text("Showing watcher", timeout=WAIT_MS)
    finally:
        page.context.close()


def test_only_a_console_owner_reads_the_job_even_when_a_job_id_is_reported(console, browser):
    """Ownership, not the presence of a job id, decides whether Stop is possible."""
    page, calls = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(dict(MINE, owner="unverified"))],
        ("GET", "/api/jobs/id"): [_detail(JOB)],
    })
    try:
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Running")
        expect(page.locator("#watcher-stop")).to_be_hidden()
        assert all(c[1] == "/api/watcher" for c in calls)
    finally:
        page.context.close()


def _slow_stop():
    """A job whose graceful stop was asked two minutes ago, past SLOW_STOP_MS."""
    return dict(JOB, state_version=5, stop_requested_ms=int(time.time() * 1000) - 120_000)


def test_force_stop_is_not_offered_during_the_first_minute(console, browser):
    """A fresh graceful stop just waits; Force stop is no shortcut around it."""
    asked = dict(JOB, state_version=5, stop_requested_ms=int(time.time() * 1000))
    page, _ = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(MINE)],
        ("GET", "/api/jobs/id"): [_detail(asked)],
    })
    try:
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Stopping")
        page.wait_for_timeout(4000)                 # at least one poll later
        expect(page.locator("#watcher-force")).to_be_hidden()
        expect(page.locator("#watcher-force-confirm")).to_be_hidden()
    finally:
        page.context.close()


def test_force_stop_needs_a_confirm_and_ends_as_force_stopped(console, browser):
    """The whole forced path (Codex's API shape, hive #9154): the button after a
    minute, a warning that Keep waiting backs out of, the POST with the job's
    identity, then Force stopped once the watcher is gone."""
    slow = _slow_stop()
    forced = dict(slow, state_version=6)
    ended = dict(forced, state="failed", state_version=7, outcome="force_stopped", exit_code=1)
    page, calls = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(MINE)],
        ("GET", "/api/jobs/id"): [_detail(slow)],
        ("POST", "/api/watcher/force-stop"): [_reply({"job": forced}, 202)],
    })
    try:
        _settled(page)
        force = page.locator("#watcher-force")
        confirm = page.locator("#watcher-force-confirm")
        expect(force).to_be_visible()
        force.click()
        expect(confirm).to_be_visible()
        expect(confirm).to_contain_text("half-written")
        expect(force).to_be_hidden()
        page.wait_for_timeout(4000)                 # the warning survives a poll
        expect(confirm).to_be_visible()
        page.click("#watcher-force-no")
        expect(confirm).to_be_hidden()
        expect(force).to_be_visible()
        assert not [c for c in calls if c[0] == "POST"]
        force.click()
        page.click("#watcher-force-yes")
        expect(page.locator("#watcher-stop-note")).to_contain_text("Force stop requested", timeout=WAIT_MS)
        expect(force).to_be_hidden()
        expect(confirm).to_be_hidden()
        posts = [c for c in calls if c[0] == "POST"]
        assert posts == [("POST", "/api/watcher/force-stop",
                          {"job_id": JOB_ID, "nonce": JOB["nonce"], "state_version": 5})]
        # The runner ends the job; the watcher reads Stopped on a later poll.
        page.context.unroute("**/api/watcher")
        page.context.unroute(f"**/api/jobs/{JOB_ID}")
        page.context.route("**/api/watcher", lambda r: r.fulfill(
            status=200, content_type="application/json", headers={STATUS_MARK: "1"},
            body=json.dumps(dict(STOPPED))))
        page.context.route(f"**/api/jobs/{JOB_ID}", lambda r: r.fulfill(
            status=200, content_type="application/json", headers={STATUS_MARK: "1"},
            body=json.dumps({"job": ended, "events": [], "next_event": None})))
        expect(page.locator("#watcher-state")).to_have_text("Force stopped", timeout=WAIT_MS)
        note = page.locator("#watcher-stop-note")
        expect(note).to_contain_text("may be half-finished")
        expect(note.get_by_role("button", name="Open job")).to_be_visible()
        expect(page.locator("#watcher-stop")).to_be_hidden()
    finally:
        page.context.close()


@pytest.mark.parametrize("error,status,text", [
    ({"error": "NOT_STOPPABLE", "message": "NOT_STOPPABLE"}, 409,
     "can't be force stopped from the console: it isn't in a state that can be stopped right now."),
    ({"error": "STALE", "message": "Version moved."}, 409, "status changed while you clicked"),
    ({"error": "INTERNAL", "message": "Disk unhappy."}, 500, "Couldn't ask the watcher to force stop: Disk unhappy."),
])
def test_a_refused_force_stop_says_why_and_offers_it_again(console, browser, error, status, text):
    page, _ = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(MINE)],
        ("GET", "/api/jobs/id"): [_detail(_slow_stop())],
        ("POST", "/api/watcher/force-stop"): [_reply(error, status)],
    })
    try:
        _settled(page)
        page.click("#watcher-force")
        page.click("#watcher-force-yes")
        expect(page.locator("#watcher-stop-error")).to_contain_text(text, timeout=WAIT_MS)
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Stopping")
        expect(page.locator("#watcher-stop-note")).not_to_contain_text("Force stop requested")
        expect(page.locator("#watcher-force")).to_be_visible()
        expect(page.locator("#watcher-force")).to_be_enabled()
        expect(page.locator("#watcher-force-confirm")).to_be_hidden()
    finally:
        page.context.close()


def test_a_stopped_watcher_reads_stopped_even_before_its_job_row_closes(console, browser):
    """The watcher's own Stopped verdict wins over a job row that still says
    running with a stop requested: no Stopping, and no second Stop offered."""
    asked = dict(JOB, stop_requested_ms=int(time.time() * 1000))
    page, _ = _page(browser, console, {
        ("GET", "/api/watcher"): [_reply(dict(STOPPED, owner="console", job_id=JOB_ID))],
        ("GET", "/api/jobs/id"): [_detail(asked)],
    })
    try:
        _settled(page)
        expect(page.locator("#watcher-state")).to_have_text("Stopped")
        expect(page.locator("#watcher-stop")).to_be_hidden()
        expect(page.locator("#watcher-stop-note")).to_be_hidden()
    finally:
        page.context.close()
