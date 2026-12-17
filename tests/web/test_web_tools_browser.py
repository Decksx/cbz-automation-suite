"""M5 tool runner in installed Edge, over a disposable authenticated real server.

Preview always goes to the real server, so the command shown is the registry's
real launch for a real configured library root. Run requests are always
intercepted, so no test here can admit a job or let a runner be born; the
route tests (test_m4c_tool_routes.py) own the server side of /runs. The status
card's watcher request is routed too, so its real observer never runs here.
"""
import json

import pytest

from comic_automation.web.tool_routes import _MESSAGES
from test_web_browser_smoke import browser, _login_url  # noqa: F401
from test_web_server import _start, _wait_for_session, _reap
from web_support import private_dir

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

STAGES = ["sanitize", "archive", "organize", "metadata", "names"]
# A real preview hashes the source tree for the seal: ~0.2 s alone, but a full
# xdist run on this desktop twice pushed a fresh server past the default 5 s.
SERVER_WORK_MS = 30_000


@pytest.fixture
def console(tmp_path):
    library = tmp_path / "Library"
    series = library / "Series"
    series.mkdir(parents=True)
    root = private_dir(tmp_path / "console", config=f"[paths]\nlibrary = ['{library}']\n")
    process = _start(root)
    try:
        yield _wait_for_session(root, process), series
    finally:
        _reap(process)


# On login main.js asks GET /api/watcher for the status card. Unrouted, this
# server's default observer would read the real watcher source's WATCH_FOLDER
# and probe the machine, which nothing here is about (codex-lead, #243). Every
# page routes it, before its first navigation, to the fixed 12-key "can't tell"
# DTO, and marks the reply so the check below can prove none reached the server.
STATUS_MARK = "x-test-fixture"
STATUS = {"state": "unknown", "owner": "unverified", "pid": None, "job_id": None, "display_command": None,
          "identity_key": None, "scan_ok": False, "observed_at": None, "observed_via": [], "cached": False,
          "age_ms": None, "reason": "observation_unavailable"}
_status_replies = []


@pytest.fixture(autouse=True)
def _watcher_status_stays_isolated():
    """After each test that opened a page, every watcher status reply must have
    come from the route. Tests that open no page (none today) check nothing."""
    _status_replies.clear()
    yield
    assert all(reply.headers.get(STATUS_MARK) == "1" for reply in _status_replies), \
        "a watcher status request reached the real server"


def _answer_status(route):
    route.fulfill(status=200, content_type="application/json", headers={STATUS_MARK: "1"},
                  body=json.dumps(STATUS))


def _await_status(page, timeout_ms=SERVER_WORK_MS):
    """Wait until a status reply has actually been recorded. The card's text
    can't be the signal: it starts as "Not checked", which is already non-empty,
    so a late reply would be missed (codex-lead, #245). Waiting on the page
    also lets Playwright deliver the response event this list is fed by."""
    for _ in range(max(1, timeout_ms // 50)):
        if _status_replies:
            return
        page.wait_for_timeout(50)
    raise AssertionError("the status card never got a reply, so isolation wasn't exercised")


def _await_held(page, held, timeout_ms=SERVER_WORK_MS):
    """Return the request a route is holding, once Playwright has delivered it.
    A click sets aria-busy synchronously, but the route handler that appends
    to *held* runs later, so busy alone doesn't mean the request is held yet.
    Popping straight away failed CI on #248 with 'pop from empty list'."""
    for _ in range(max(1, timeout_ms // 50)):
        if held:
            return held.pop()
        page.wait_for_timeout(50)
    raise AssertionError("the routed request never arrived")


def test_a_held_request_is_awaited_not_assumed():
    """No browser: the fake page delivers the held request only on its first
    wait, as Playwright does when the handler runs after the click returns."""
    held = []

    class Page:
        waits = 0

        def wait_for_timeout(self, ms):
            Page.waits += 1
            if Page.waits == 1:
                held.append("route")

    assert _await_held(Page(), held) == "route" and held == []
    with pytest.raises(AssertionError, match="never arrived"):
        _await_held(Page(), held, timeout_ms=100)


def _page(browser, session, answer=_answer_status, **context):
    """Open the console. *answer* handles the routed status request; only the
    late-reply witness replaces it."""
    page = browser.new_context(**context).new_page()
    page.on("response", lambda response: _status_replies.append(response)
            if response.url.endswith("/api/watcher") else None)
    page.route("**/api/watcher", answer)
    page.goto(_login_url(session))
    expect(page.locator("#tool-title")).to_have_text("Library Maintenance", timeout=SERVER_WORK_MS)
    if answer is _answer_status:
        _await_status(page)
    return page


def test_a_late_status_reply_is_awaited_not_assumed(console, browser):
    """The card's request is held in the route, so no reply exists yet while
    the page already shows its tools and "Not checked". The wait must not
    return until the held request is answered. The request never leaves the
    route: it's answered from the fixture, never continued to the server."""
    session, _ = console
    held = []
    page = _page(browser, session, answer=lambda route: held.append(route))
    for _ in range(200):                         # the route handler runs asynchronously
        if held:
            break
        page.wait_for_timeout(50)
    assert held and not _status_replies
    expect(page.locator("#watcher-state")).to_have_text("Not checked")
    with pytest.raises(AssertionError, match="never got a reply"):
        _await_status(page, timeout_ms=500)
    _answer_status(held[0])
    _await_status(page)
    expect(page.locator("#watcher-state")).to_have_text("Unknown", timeout=SERVER_WORK_MS)


def _preview(page):
    """Click Preview and wait for the server's answer. The click sets aria-busy
    synchronously, so "false" afterwards means the request has settled."""
    page.click("#tool-preview")
    expect(page.locator("#tools")).to_have_attribute("aria-busy", "false", timeout=SERVER_WORK_MS)


def _record(page, path, replies=None):
    """Record JSON request bodies to *path*. With *replies*, answer from that
    list's head (a callable taking the route); without, pass through to the server."""
    sent = []

    def handle(route):
        sent.append(route.request.post_data_json)
        if replies:
            return replies.pop(0)(route)
        return route.continue_()
    page.route(f"**{path}", handle)
    return sent


def _previews(page):
    """Keep each real preview response body. Observed, not routed: route.fetch()
    resolves the <label>.localhost host outside the browser, which CI's runner
    can't (getaddrinfo ENOTFOUND, #226's first CI run)."""
    seen = []

    def handle(response):
        if response.url.endswith("/api/tools/maintenance/preview"):
            seen.append(response.json())
    page.on("response", handle)
    return seen


def test_run_sends_exactly_the_previewed_values_once(console, browser):
    session, series = console
    page = _page(browser, session, viewport={"width": 1280, "height": 900})
    try:
        previews = _previews(page)
        sent = _record(page, "/api/tools/maintenance/runs",
                       [lambda route: route.fulfill(status=202, json={"job_id": "01TESTJOB"})])
        # Maintenance is launchable and the watcher previewable only, so both
        # are offered and maintenance (first by id) is the one loaded. This test
        # never picks the watcher: its preview would observe the real machine.
        expect(page.locator("#tool-pick-row")).to_be_visible()
        assert page.eval_on_selector_all("#tool-pick option", "(os) => os.map((o) => o.value)") == [
            "maintenance", "watcher"]
        expect(page.locator("#tool-pick")).to_have_value("maintenance")
        assert page.evaluate("[...document.querySelectorAll('#tools input, #tools select')]"
                             ".every((e) => e.labels.length > 0)")
        page.fill("#tool-root", str(series))
        # Unchecking then rechecking a stage must not reorder the sealed list.
        page.click("#tool-stages-sanitize")
        page.click("#tool-stages-sanitize")
        _preview(page)
        expect(page.locator("#tool-mode")).to_have_text("DRY RUN: CHANGES NOTHING")
        expect(page.locator("#tool-preview-heading")).to_be_focused()
        command = page.locator("#tool-command").inner_text()
        assert "-m scripts.cbz_workflows maintenance" in command and "--dry-run" in command
        assert str(series) in command
        expect(page.locator("#tool-confirm-row")).to_be_hidden()
        expect(page.locator("#tool-run")).to_be_enabled()

        # Any edit spends the preview: Run can't send values that weren't previewed.
        page.select_option("#tool-workers", "4")
        expect(page.locator("#tool-preview-panel")).to_be_hidden()
        expect(page.locator("#tool-run")).to_be_disabled()
        expect(page.locator("#tools-status")).to_have_text("Settings changed. Preview again before running.")
        _preview(page)
        expect(page.locator("#tool-command")).to_contain_text("--workers 4")

        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#tool-run")
        expect(page.locator("#tools-status")).to_have_text("Job 01TESTJOB started. It's open in Jobs below.")
        assert sent == [{
            "params": {"root": str(series), "dry_run": True, "stages": STAGES, "sort": "newest",
                       "full_rescan": False, "restart": False, "rules": [], "metadata_dedupe": True,
                       "names_only": False, "workers": "4"},
            "seal_digest": previews[-1]["seal_digest"], "confirm_normal_run": False}]
        # The preview is spent: neither the button nor a dispatched click sends again.
        expect(page.locator("#tool-preview-panel")).to_be_hidden()
        expect(page.locator("#tool-run")).to_be_disabled()
        page.evaluate("document.querySelector('#tool-run').dispatchEvent(new MouseEvent('click'))")
        expect(page.locator("#tools-status")).to_have_text("Job 01TESTJOB started. It's open in Jobs below.")
        assert len(sent) == 1
    finally:
        page.context.close()


def test_a_value_changed_without_an_event_is_not_run(console, browser):
    """Script and some autofill set values without firing input/change, so the
    panel stays up; Run compares the form with the preview and refuses itself."""
    session, series = console
    page = _page(browser, session)
    try:
        sent = _record(page, "/api/tools/maintenance/runs",
                       [lambda route: route.fulfill(status=202, json={"job_id": "01NEVER"})])
        page.fill("#tool-root", str(series))
        _preview(page)
        expect(page.locator("#tool-run")).to_be_enabled()
        page.evaluate("document.querySelector('#tool-workers').value = '2'")
        page.click("#tool-run")
        expect(page.locator("#tools-status")).to_have_text("Settings changed. Preview again before running.")
        expect(page.locator("#tool-preview-panel")).to_be_hidden()
        assert sent == []
    finally:
        page.context.close()


def test_a_refused_path_is_shown_beside_its_field(console, browser, tmp_path):
    session, series = console
    page = _page(browser, session)
    try:
        page.fill("#tool-root", str(tmp_path))                   # real, but outside the library root
        _preview(page)
        error = page.locator("#tool-root-error")
        expect(error).to_have_text("This folder isn't inside a configured library folder.")
        expect(page.locator("#tool-root")).to_have_attribute("aria-invalid", "true")
        expect(page.locator("#tool-root")).to_be_focused()
        assert "tool-root-error" in page.locator("#tool-root").get_attribute("aria-describedby")
        expect(page.locator("#tool-preview-panel")).to_be_hidden()
        page.fill("#tool-root", str(series))
        _preview(page)
        expect(page.locator("#tool-mode")).to_have_text("DRY RUN: CHANGES NOTHING")
        expect(error).to_be_hidden()
        assert page.locator("#tool-root").get_attribute("aria-invalid") is None
    finally:
        page.context.close()


def test_a_normal_run_needs_confirmation_and_shows_the_servers_refusal(console, browser):
    """The run reply is the server's own INCOMPATIBLE body (watcher unknown, M4c).
    It is intercepted because a real submit from inside a Job Object (this shell,
    CI) refuses earlier with DETACHED_RUNNER_PARENT_IN_JOB; the real job list
    still proves nothing was admitted."""
    session, series = console
    page = _page(browser, session)
    try:
        sent = _record(page, "/api/tools/maintenance/runs", [lambda route: route.fulfill(
            status=409, json={"error": "INCOMPATIBLE", "message": _MESSAGES["INCOMPATIBLE"]})])
        page.fill("#tool-root", str(series))
        page.click("#tool-dry_run")
        _preview(page)
        expect(page.locator("#tool-mode")).to_have_text("NORMAL RUN: CHANGES FILES")
        assert "--dry-run" not in page.locator("#tool-command").inner_text()
        expect(page.locator("#tool-stop")).to_contain_text("can't be stopped from the console")
        expect(page.locator("#tool-confirm-row")).to_be_visible()
        expect(page.locator("#tool-run")).to_be_disabled()
        page.click("#tool-confirm")
        expect(page.locator("#tool-run")).to_be_enabled()
        page.click("#tool-run")
        expect(page.locator("#tools-notice")).to_contain_text("watcher's state can't be confirmed")
        expect(page.locator("#tools-status")).to_have_text("The job was not started.")
        assert len(sent) == 1 and sent[0]["confirm_normal_run"] is True
        assert sent[0]["params"]["dry_run"] is False
        page.click("#jobs-refresh")
        expect(page.locator("#jobs-status")).to_have_text("Showing 0 jobs, newest first.")

        # A fresh preview starts unconfirmed: confirmation never carries over.
        _preview(page)
        expect(page.locator("#tool-mode")).to_have_text("NORMAL RUN: CHANGES FILES")
        assert not page.locator("#tool-confirm").is_checked()
        expect(page.locator("#tool-run")).to_be_disabled()
    finally:
        page.context.close()


def test_stale_unconfirmed_silent_and_slow_runs_are_never_retried(console, browser):
    session, series = console
    page = _page(browser, session)
    held = []
    replies = [
        lambda route: route.fulfill(status=409, json={"error": "PREVIEW_STALE",
                                                      "message": "Something changed since the preview."}),
        lambda route: route.fulfill(status=202, json={"job_id": "01ADMITTED", "spawn": "unconfirmed"}),
        lambda route: route.abort(),
        # #226 review P2: a 5xx can follow a committed admission (#224's missing
        # 202 phrase did exactly that), so it must read as unknown, not refused.
        lambda route: route.fulfill(status=500, json={"error": "INTERNAL", "message": "Internal error."}),
        lambda route: route.fulfill(status=503, json={"error": "TOOL_UNAVAILABLE",
                                                      "message": "Tools are unavailable right now."}),
        held.append,
    ]
    try:
        sent = _record(page, "/api/tools/maintenance/runs", replies)
        page.fill("#tool-root", str(series))

        def preview_and_run():
            _preview(page)
            expect(page.locator("#tool-run")).to_be_enabled()
            page.click("#tool-run")

        preview_and_run()
        expect(page.locator("#tools-notice")).to_have_text("Something changed since the preview.")
        expect(page.locator("#tools-status")).to_have_text("Preview again before running.")
        expect(page.locator("#tool-preview-panel")).to_be_hidden()

        preview_and_run()
        expect(page.locator("#tools-notice")).to_contain_text("couldn't confirm it started")
        expect(page.locator("#tools-notice")).to_contain_text("Don't run it again")
        expect(page.locator("#tools-status")).to_have_text("Job 01ADMITTED accepted; start not confirmed.")

        preview_and_run()
        expect(page.locator("#tools-notice")).to_contain_text("may or may not have started")
        expect(page.locator("#tool-preview-panel")).to_be_hidden()
        assert len(sent) == 3                                     # the failed request was not resent

        for message in ("Internal error.", "Tools are unavailable right now."):
            preview_and_run()
            expect(page.locator("#tools-notice")).to_have_text(
                f"The console reported an error ({message}), so the job may or may not have started. "
                "Check Jobs before running again.")
            expect(page.locator("#tools-status")).to_have_text("Job state unknown.")
            expect(page.locator("#tool-preview-panel")).to_be_hidden()
        assert len(sent) == 5

        preview_and_run()
        expect(page.locator("#tools")).to_have_attribute("aria-busy", "true")
        expect(page.locator("#tool-run")).to_be_disabled()
        expect(page.locator("#tool-preview")).to_be_disabled()
        calls = page.evaluate("""() => {
            const fetch = window.fetch;
            let calls = 0;
            window.fetch = (...args) => { calls++; return fetch(...args); };
            document.querySelector('#tool-run').dispatchEvent(new MouseEvent('click'));
            document.querySelector('#tool-form').requestSubmit();
            window.fetch = fetch;
            return calls;
        }""")
        assert calls == 0
        _await_held(page, held).fulfill(status=202, json={"job_id": "01SLOW"})
        expect(page.locator("#tools-status")).to_have_text("Job 01SLOW started. It's open in Jobs below.")
        expect(page.locator("#tools")).to_have_attribute("aria-busy", "false")
        assert len(sent) == 6
    finally:
        page.context.close()


def test_an_edit_during_a_pending_preview_discards_its_answer(console, browser):
    """#226 review P3 (connector P2): settings stay editable while a preview is
    pending, and the late answer for the old values must not offer Run."""
    session, series = console
    page = _page(browser, session)
    held = []
    try:
        page.route("**/api/tools/maintenance/preview", lambda route: held.append(route))
        page.fill("#tool-root", str(series))
        page.click("#tool-preview")
        expect(page.locator("#tools")).to_have_attribute("aria-busy", "true")
        page.select_option("#tool-workers", "2")
        # Release before unrouting: Playwright 1.65 (CI) settles a pending route
        # itself on unroute, and a later continue_ raises "already handled".
        _await_held(page, held).continue_()                     # the real answer, for the old values
        page.unroute("**/api/tools/maintenance/preview")
        expect(page.locator("#tools")).to_have_attribute("aria-busy", "false", timeout=SERVER_WORK_MS)
        expect(page.locator("#tools-status")).to_have_text(
            "Settings changed while previewing. Preview again before running.")
        expect(page.locator("#tool-preview-panel")).to_be_hidden()
        expect(page.locator("#tool-run")).to_be_disabled()
        _preview(page)                                          # a fresh preview of what's on screen works
        expect(page.locator("#tool-command")).to_contain_text("--workers 2")
    finally:
        page.context.close()


def test_preview_text_is_never_markup(console, browser):
    session, series = console
    page = _page(browser, session)
    injection = '<img src=x onerror="window.injected=true">'
    try:
        page.route("**/api/tools/maintenance/preview", lambda route: route.fulfill(json={
            "seal_digest": "0" * 64, "display": injection, "dry_run": True, "readonly": True,
            "effects": [], "stop": {"mode": "none", "reason": injection}}))
        page.fill("#tool-root", str(series))
        _preview(page)
        expect(page.locator("#tool-command")).to_have_text(injection)
        assert page.locator("#tools img").count() == 0
        assert page.evaluate("window.injected === undefined")
    finally:
        page.context.close()
