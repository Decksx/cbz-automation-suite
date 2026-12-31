"""The one real-browser smoke test (design §12), driving the installed Edge.

Covers what only a browser can prove: the bootstrap code exchange, the cookie
flags as the browser stores them, a CSRF-protected POST refused without its
header, a cross-origin fetch blocked by the browser, and a reused code
refused. The SSE resume check named in §12 waits for M3, which adds the stream.

Skipped when Playwright or Edge is unavailable; CI installs Playwright from
.github/requirements-ci.txt and windows-latest ships Edge, so no browser is
downloaded.
"""

from __future__ import annotations

import getpass
import importlib.metadata
import json
import os
import urllib.parse
import urllib.request
from pathlib import Path

import pytest
from browser_evidence import evidence_for, launch_summary

sync_api = pytest.importorskip("playwright.sync_api")

from test_web_server import _reap, _start, _wait_for_session  # noqa: E402  (shared server start-up)
from web_support import private_dir  # noqa: E402


@pytest.fixture
def console(tmp_path, request):
    state = private_dir(tmp_path / "web-console")
    proc = _start(state)
    try:
        session = _wait_for_session(state, proc)
        evidence_for(request).watch_server(proc, session['port'])
        yield session
    finally:
        _reap(proc)


# On login main.js asks GET /api/watcher for the status card. A disposable
# console server answers it with its default observer, which reads the REAL
# watcher source's WATCH_FOLDER and probes the machine (codex-lead, #243/#8171).
# So every context this fixture opens routes that request, before any page can
# navigate, to the fixed 12-key "can't tell" DTO, marked with STATUS_MARK.
# Stubs a test installs itself take precedence and must carry the mark too.
# After the test, every status reply must carry it (none reached a server), and
# a test that loaded the console must have asked at least once (the isolation
# was exercised). A test that deliberately reads the real route, against a
# temporary root, requests the `real_watcher_status` fixture to opt out.
STATUS_MARK = "x-test-fixture"
STATUS = {"state": "unknown", "owner": "unverified", "pid": None, "job_id": None, "display_command": None,
          "identity_key": None, "scan_ok": False, "observed_at": None, "observed_via": [], "cached": False,
          "age_ms": None, "reason": "observation_unavailable"}


def _is_status(url: str) -> bool:
    return urllib.parse.urlsplit(url).path == "/api/watcher"


def _isolate_watcher_status(context, seen: dict) -> None:
    context.route(lambda url: _is_status(url), lambda route: route.fulfill(
        status=200, content_type="application/json", headers={STATUS_MARK: "1"}, body=json.dumps(STATUS)))
    context.on("request", lambda req: seen["asked"].append(req.url) if _is_status(req.url) else None)
    context.on("response", lambda res: seen["marks"].append(res.headers.get(STATUS_MARK) == "1")
               if _is_status(res.url) else None)
    context.on("response", lambda res: seen["sessions"].append(res.url)
               if urllib.parse.urlsplit(res.url).path == "/api/session" else None)


@pytest.fixture
def browser(request, monkeypatch):
    isolate = "real_watcher_status" not in request.fixturenames
    seen = {"asked": [], "marks": [], "sessions": []}
    with sync_api.sync_playwright() as p:
        try:
            # Explicit automation enables the read-only CDP switch inspection.
            # This was already a default in the earlier pinned driver.
            b = p.chromium.launch(channel="msedge", headless=True, args=['--enable-automation'])
        except Exception as exc:  # Edge missing on this machine
            pytest.skip(f"Edge not available: {exc}")
        try:
            evidence = evidence_for(request)
            inspector = b.new_browser_cdp_session()
            evidence.browser = {'version': b.version, **launch_summary(
                inspector.send('Browser.getBrowserCommandLine')['arguments'])}
            inspector.detach()
            new_context = b.new_context
            def observed_context(*args, **kwargs):
                context = new_context(*args, **kwargs)
                evidence.attach(context)
                if isolate:
                    _isolate_watcher_status(context, seen)
                return context
            monkeypatch.setattr(b, 'new_context', observed_context)
            yield b
            if isolate:
                assert all(seen["marks"]), "a watcher status request reached a real server"
                assert not seen["sessions"] or seen["asked"], \
                    "the console loaded but never asked for watcher status, so isolation wasn't exercised"
        finally:
            b.close()


def _playwright_pin_hint() -> str:
    """The installed and pinned Playwright, for a failure that's really the install.

    The TcpPortRandomizationWin mitigation comes from Playwright's own default
    launch flags, not from this suite, so an older Playwright on a developer
    PC fails here while CI passes. A bare ``assert False`` didn't say that
    (it took 1.48.0 against the 1.65.1 pin to find out, 2026-12-31).
    """
    pins = Path(__file__).resolve().parents[2] / ".github" / "requirements-ci.txt"
    pinned = next((line.split("==", 1)[1].strip() for line in pins.read_text(encoding="utf-8").splitlines()
                   if line.startswith("playwright==")), "no pin found")
    return (f"Edge was launched without TcpPortRandomizationWin in --disable-features. Installed "
            f"Playwright is {importlib.metadata.version('playwright')}; CI pins {pinned} "
            f"(.github/requirements-ci.txt), whose default flags include it. If those differ, install "
            f"the pin: python -m pip install -r .github/requirements-ci.txt")


def test_installed_browser_keeps_upstream_network_and_security_defaults(browser, request):
    """Inspect the real launch, so an obsolete CI pin fails before more retries."""
    summary = evidence_for(request).browser
    assert summary['feature_arguments'] == 1  # a second flag would replace upstream's list
    assert summary['https_upgrades_disabled']
    assert not summary['web_security_disabled']
    if os.name == 'nt':
        assert summary['tcp_randomization_disabled'], _playwright_pin_hint()


_SW_PAGE = b"""<!doctype html><script>
navigator.serviceWorker.register('/sw.js', {scope: '/'}).then(() => navigator.serviceWorker.ready)
  .then(() => { document.title = 'registered'; });
</script>"""
# Answers every request on its origin with a marker, without contacting the server.
_SW_SCRIPT = b"""self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => e.respondWith(new Response('SERVICE-WORKER-MARKER',
  {headers: {'Content-Type': 'text/html'}})));"""


def _register_worker_on_fresh_port(context) -> int:
    """Play an earlier listener: install a service worker on 127.0.0.1:<port>
    and localhost:<port> (every spelling a console used to answer on), then
    free the port."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    class Earlier(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body, ctype = (_SW_SCRIPT, "text/javascript") if self.path == "/sw.js" else (_SW_PAGE, "text/html")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    earlier = ThreadingHTTPServer(("127.0.0.1", 0), Earlier)
    threading.Thread(target=earlier.serve_forever, daemon=True).start()
    port = earlier.server_address[1]
    for host in ("127.0.0.1", "localhost"):
        page = context.new_page()
        page.goto(f"http://{host}:{port}/")
        page.wait_for_function("document.title === 'registered'")
        page.close()
    earlier.shutdown()
    earlier.server_close()
    return port


def test_a_service_worker_left_on_a_reused_port_cannot_reach_the_console(browser, tmp_path, request):
    """codex-lead's R3 on #151, the strong form: even on the *same* port an
    earlier program used, its service worker cannot touch the console. Browser
    pages use <random label>.localhost:<port>, an origin new each run; the old
    worker belongs to 127.0.0.1/localhost:<port>. The control step shows the
    old worker is still installed and active on that port."""
    context = browser.new_context()
    old_port = _register_worker_on_fresh_port(context)
    state = private_dir(tmp_path / "web-console")
    proc = _start(state, "--port", str(old_port))  # the later --port wins over _start's 0
    try:
        session = _wait_for_session(state, proc)
        evidence_for(request).watch_server(proc, session['port'])
        assert session["port"] == old_port

        control = context.new_page()  # the worker still answers on the old spelling
        response = control.goto(f"http://127.0.0.1:{old_port}/anything")
        assert response.from_service_worker and "SERVICE-WORKER-MARKER" in control.content()
        control.close()

        page = context.new_page()
        # main.js asks for watcher status only after "Signed in" and an awaited
        # GET /api/config, so on a slow runner the test could end in between and
        # trip the fixture's "never asked for watcher status" check (#259).
        # Waiting for that request keeps the isolation check meaningful.
        with page.expect_request(lambda req: _is_status(req.url)):
            response = page.goto(_login_url(session))
            assert not response.from_service_worker
            sync_api.expect(page.locator("#who")).to_have_text(f"Signed in: {getpass.getuser()}")
        assert page.evaluate("navigator.serviceWorker.controller") is None
    finally:
        _reap(proc)
    context.close()


def _login_url(session: dict) -> str:
    """The sign-in URL the server returns, on this run's <label>.localhost host."""
    port = session["port"]
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/bootstrap", method="POST",
                                 headers={"X-Launcher-Secret": session["launcher_secret"]})
    with urllib.request.urlopen(req, timeout=10) as res:
        return json.load(res)["login_url"]


def test_browser_sign_in_csrf_cross_origin_and_code_reuse(console, browser):
    port = console["port"]
    url = _login_url(console)
    context = browser.new_context()
    page = context.new_page()

    # Bootstrap code -> session cookie -> the shell loads its session.
    page.goto(url)
    host = urllib.parse.urlsplit(url).netloc
    assert host.endswith(f".localhost:{port}") and page.url == f"http://{host}/"
    sync_api.expect(page.locator("#who")).to_have_text(f"Signed in: {getpass.getuser()}")
    cookie = next(c for c in context.cookies() if c["name"].startswith("cbz_console_"))
    assert cookie["httpOnly"] and cookie["sameSite"] == "Strict"
    # The cookie is invisible to page script; the browser key left the URL for sessionStorage.
    assert "cbz_console_" not in page.evaluate("document.cookie")
    assert "#" not in page.url and page.evaluate("sessionStorage.getItem('cbz-console-key')")

    # The cookie alone is not a session. A same-origin POST without the CSRF
    # header is refused; with it, it passes every guard and reaches routing
    # (404: no such endpoint in M2).
    statuses = page.evaluate("""async () => {
        const key = {'X-Session-Key': sessionStorage.getItem('cbz-console-key')};
        const post = (headers) => fetch('/api/nothing', {method: 'POST', body: '{}',
            headers: {'Content-Type': 'application/json', ...key, ...headers}}).then(r => r.status);
        const csrf = (await (await fetch('/api/session', {headers: key})).json()).csrf_token;
        const cookieOnly = await fetch('/api/session').then(r => r.status);
        return [cookieOnly, await post({}), await post({'X-CSRF-Token': csrf})];
    }""")
    assert statuses == [401, 403, 404]  # cookie alone; no CSRF; everything

    # A page on another origin cannot read the API or post to it: the browser
    # blocks it (no CORS headers), before the server's own Origin check.
    other = context.new_page()
    other.goto(f"http://127.0.0.1:{port}/api/health")  # same server, different origin
    blocked = other.evaluate(f"""async () => {{
        const results = [];
        for (const init of [{{credentials: 'include'}},
                            {{method: 'POST', credentials: 'include', body: '{{}}',
                              headers: {{'Content-Type': 'application/json'}}}}]) {{
            try {{ await fetch('http://{host}/api/session', init); results.push('allowed'); }}
            catch (e) {{ results.push('blocked'); }}
        }}
        return results;
    }}""")
    assert blocked == ["blocked", "blocked"]

    # The same login link a second time is refused.
    response = page.goto(url)
    assert response.status == 401

    # A second launch in the same browser (a new tab) must not lock out the
    # first tab, before or after the first tab reloads.
    first = context.new_page()
    first.goto(_login_url(console))
    sync_api.expect(first.locator("#who")).to_have_text(f"Signed in: {getpass.getuser()}")
    second = context.new_page()
    second.goto(_login_url(console))
    sync_api.expect(second.locator("#who")).to_have_text(f"Signed in: {getpass.getuser()}")
    session_status = """() => fetch('/api/session', {headers: {'X-Session-Key': sessionStorage.getItem('cbz-console-key')}})
                              .then(r => r.status)"""
    assert first.evaluate(session_status) == 200
    first.reload()
    sync_api.expect(first.locator("#who")).to_have_text(f"Signed in: {getpass.getuser()}")
    context.close()
