"""The watcher's settings form in installed Edge, against fixture routes (M6b contract §HTTP and form).

Most cases route the tool list and preview answer to isolate form behavior.
The real catalogue/preview/Start cases below use a temporary registry and ledger.
The fixture list offers the watcher unless a test says otherwise, and each preview body
is recorded and answered with a fixture. The schema and defaults come from the
real server, so the form is built from the reviewed watcher.json. No request
in the routed cases can admit a job; the real-route cases record runner spawn.

The status card's automatic GET /api/watcher is also routed, before the first
navigation. Unrouted, the real server's default observer would read the real
watcher source's WATCH_FOLDER and probe the machine (codex-lead, #243). The
`pages` fixture checks after every test that each such request was answered by
the fixture, which marks its replies, and so never reached the server.

What these tests pin is what the form SENDS, because the server is strict about
it: a value for a switched-off setting is refused, an explicit empty stage list
is refused, and stages are read in order and stop at the first empty one. Every
recorded body is also resolved by the real argv builder, and the default form
is compared with Tk's own command for its defaults.
"""
import json
import os

import pytest

from comic_automation.web.argv import ArgvError, build_argv, resolve_params
from comic_automation.web.tool_schema import load_registry, validate_tool
from test_web_browser_smoke import browser, _login_url  # noqa: F401
from test_web_tools_browser import console, SERVER_WORK_MS  # noqa: F401
from test_web_watcher_schema import _tk_command
from test_web_watcher_registry_construction import fixture as registry_fixture  # noqa: F401

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

TOOL = load_registry()["watcher"]


# The media-naming registry is a ``fixed`` parameter: the console supplies it
# from configuration (ConsoleConfig.fixed_values), never the browser. These
# tests supply the same default a LaunchRegistry without configuration uses.
from comic_automation.web import argv as _argv
from comic_automation.web.launch_registry import DEFAULT_NUMBER_STYLE_REGISTRY

FIXED = {"naming.number_style_registry": DEFAULT_NUMBER_STYLE_REGISTRY}
# Always emitted last: the registry is the watcher schema's final parameter.
REGISTRY_ARGS = ["--number-style-registry", DEFAULT_NUMBER_STYLE_REGISTRY]


def build_argv(tool, supplied, fixed=FIXED):
    return _argv.build_argv(tool, supplied, fixed)


def resolve_params(tool, supplied, fixed=FIXED):
    return _argv.resolve_params(tool, supplied, fixed)
STOP = {"mode": "wait", "gate": "M6c-owned-graceful-stop",
        "reason": TOOL.raw["stop"]["reason"]}


MARK = "x-test-fixture"
# The fixed 12-key "can't tell" DTO, as the server's own unknown() shapes it.
STATUS = {"state": "unknown", "owner": "unverified", "pid": None, "job_id": None, "display_command": None,
          "identity_key": None, "scan_ok": False, "observed_at": None, "observed_via": [], "cached": False,
          "age_ms": None, "reason": "observation_unavailable"}


def _json(route, body, status=200):
    route.fulfill(status=status, content_type="application/json", headers={MARK: "1"}, body=json.dumps(body))


@pytest.fixture
def pages(browser):
    """Opens fixture pages and, after the test, proves every watcher status
    request on them was answered by the fixture rather than the real server."""
    seen = []

    def open_tool(session, tool_id, label, detail=None, *, launchable=True):
        """Open the console offering only *tool_id*. *detail* replaces the
        server's GET /api/tools/<id> answer; None keeps the real one. The
        listing marks the tool previewable; *launchable* False exercises the
        page's preview-only fallback independently of catalogue policy."""
        page = browser.new_context(viewport={"width": 1280, "height": 1000}).new_page()
        page.on("response", lambda response: seen.append(response)
                if response.url.endswith("/api/watcher") else None)
        # Routed before the first navigation: main.js asks for status on login.
        page.route("**/api/watcher", lambda route: _json(route, STATUS))
        listing = {"tools": [{"id": tool_id, "label": label, "domain": "test", "kind": "service",
                              "effects": "service", "dry_run_supported": False,
                              "launchable": launchable, "previewable": True}]}
        page.route("**/api/tools", lambda route: _json(route, listing))
        if detail is not None:
            page.route(f"**/api/tools/{tool_id}", lambda route: _json(route, detail))
        sent = []

        def preview(route):
            sent.append(route.request.post_data_json["params"])
            _json(route, {"seal_digest": "0" * 64, "display": f"python -m {tool_id} (fixture)",
                          "dry_run": False, "readonly": False, "effects": ["service"], "stop": STOP})
        page.route(f"**/api/tools/{tool_id}/preview", preview)
        page.goto(_login_url(session))
        expect(page.locator("#tool-title")).to_have_text(label, timeout=SERVER_WORK_MS)
        return page, sent

    yield open_tool
    assert seen, "the status card never asked for watcher status, so isolation wasn't exercised"
    assert all(response.headers.get(MARK) == "1" for response in seen), \
        "a watcher status request reached the real server"


@pytest.fixture
def watcher_page(console, pages):
    session, _ = console
    return pages(session, "watcher", "CBZ Watcher")


def _preview(page, sent):
    before = len(sent)
    page.click("#tool-preview")
    expect(page.locator("#tools")).to_have_attribute("aria-busy", "false", timeout=SERVER_WORK_MS)
    assert len(sent) == before + 1
    return sent[-1]


def _visible(page, key):
    return page.locator(f"#tool-{key}").is_visible()


def test_the_default_form_sends_tks_default_command(watcher_page):
    page, sent = watcher_page
    # Resolver on by default, so its options show; decensor off, so its don't.
    assert _visible(page, "resolver_threshold") and _visible(page, "resolver_comix_root")
    assert not _visible(page, "ai_decensor_models") and not _visible(page, "ai_decensor_archive_dir")
    params = _preview(page, sent)
    assert params == {"series_resolver": True, "resolver_comix_root": "", "resolver_manga_root": "",
                      "resolver_quarantine_root": "", "resolver_threshold": 0.95, "resolver_refresh": False,
                      "resolver_normalize_apostrophes": False, "ai_decensor": False}
    assert build_argv(TOOL, params) == _tk_command(resolve_params(TOOL, {}))[1:]
    # The preview states the stop limitation before confirmation, including that
    # closing the console, even with the desktop Stop shortcut, doesn't stop it
    # (M6b start contract, "Owners and delivery order").
    expect(page.locator("#tool-stop")).to_contain_text(
        "Closing the console doesn't stop it either, including with the Stop CBZ Console desktop shortcut.")
    # The watcher has its own Stop button now, so the generic "can't be stopped"
    # prefix other writing tools get would contradict the schema's own text.
    expect(page.locator("#tool-stop")).not_to_contain_text("Once it starts, this run can't be stopped")


def test_switched_off_settings_are_hidden_and_never_sent(watcher_page):
    page, sent = watcher_page
    page.check("#tool-ai_decensor")
    page.uncheck("#tool-series_resolver")
    assert not _visible(page, "resolver_threshold") and _visible(page, "ai_decensor_models")
    expect(page.locator("#tool-ai_decensor_models-1")).to_have_value("black_bars")
    page.select_option("#tool-ai_decensor_models-2", "mosaic")
    params = _preview(page, sent)
    assert params == {"series_resolver": False, "ai_decensor": True,
                      "ai_decensor_models": ["black_bars", "mosaic"],
                      "ai_decensor_archive_dir": "", "ai_decensor_reprocess": False}
    assert build_argv(TOOL, params)[-6:] == ["--ai-decensor-model", "black_bars",
                                             "--ai-decensor-model", "mosaic", *REGISTRY_ARGS]


def test_a_hidden_group_comes_back_with_the_values_left_in_it(watcher_page):
    page, sent = watcher_page
    page.fill("#tool-resolver_threshold", "0.99")
    page.uncheck("#tool-series_resolver")
    assert "resolver_threshold" not in _preview(page, sent)
    page.check("#tool-series_resolver")
    assert _preview(page, sent)["resolver_threshold"] == 0.99


@pytest.mark.parametrize("picks,expected", [
    (["", "", "", ""], None),                                   # nothing picked: key left out
    (["white_bars", "", "mosaic", ""], ["white_bars"]),         # stops at the first empty stage
    (["", "mosaic", "", ""], None),                             # a gap first means nothing
    (["mosaic", "white_bars", "transparent_black", "black_bars"],
     ["mosaic", "white_bars", "transparent_black", "black_bars"]),
])
def test_stages_are_read_in_order_and_stop_at_the_first_empty_one(watcher_page, picks, expected):
    page, sent = watcher_page
    page.check("#tool-ai_decensor")
    for slot, pick in enumerate(picks, start=1):
        page.select_option(f"#tool-ai_decensor_models-{slot}", pick)
    params = _preview(page, sent)
    if expected is None:
        assert "ai_decensor_models" not in params
        # Left out means the server's default, never the explicit [] it refuses.
        assert build_argv(TOOL, params)[-4:] == ["--ai-decensor-model", "black_bars", *REGISTRY_ARGS]
    else:
        assert params["ai_decensor_models"] == expected
        build_argv(TOOL, params)


def test_a_repeated_stage_is_sent_as_picked_and_the_refusal_lands_on_the_stages(watcher_page):
    """The page doesn't de-duplicate (Tk does, silently). The fixture answers
    with whatever the real argv builder says about the body actually posted, so
    a page that quietly de-duplicated would get a ready preview, not a refusal."""
    page, _ = watcher_page
    posted = []

    def preview(route):
        params = route.request.post_data_json["params"]
        posted.append(params)
        try:
            build_argv(TOOL, params)
        except ArgvError:
            return _json(route, {"error": "INVALID_PARAMETERS", "message": "Check the highlighted settings.",
                                 "details": {"errors": [{"key": "ai_decensor_models",
                                                         "code": "INVALID_PARAMETERS"}]}}, status=422)
        _json(route, {"seal_digest": "0" * 64, "display": "fixture", "dry_run": False, "readonly": False,
                      "effects": ["service"], "stop": STOP})
    page.unroute("**/api/tools/watcher/preview")
    page.route("**/api/tools/watcher/preview", preview)
    page.check("#tool-ai_decensor")
    page.select_option("#tool-ai_decensor_models-2", "black_bars")
    page.click("#tool-preview")
    expect(page.locator("#tool-ai_decensor_models-error")).to_be_visible(timeout=SERVER_WORK_MS)
    assert posted[-1]["ai_decensor_models"] == ["black_bars", "black_bars"]
    expect(page.locator("#tool-ai_decensor_models")).to_have_attribute("aria-invalid", "true")
    expect(page.locator("#tool-ai_decensor_models-1")).to_be_focused()


def _conditional_tool(conditions):
    """A synthetic bool-only tool: `enabled` plus one setting per (key, when)."""
    params = [{"key": "enabled", "type": "bool", "default": True, "label": "enabled",
               "emit": {"style": "flag", "flag": "--enabled"}}]
    params += [{"key": key, "type": "bool", "default": True, "label": key, "when": when,
                "emit": {"style": "flag", "flag": f"--{key}"}} for key, when in conditions]
    raw = {"id": "conditions", "label": "Conditions", "domain": "test", "module": "scripts.fixture",
           "parser": "scripts.fixture:build_parser", "kind": "service", "effects": "service",
           "dry_run": "unsupported", "stop": {"mode": "none"}, "params": params}
    return validate_tool(raw), {"tool": {"id": "conditions", "label": "Conditions"}, "schema": raw,
                                "defaults": {p["key"]: p["default"] for p in params}}


@pytest.mark.parametrize("d_when", [{"b": True, "a": True}, {"a": True, "b": True}],
                         ids=["b-first", "a-first"])
def test_a_dependency_shared_by_two_conditions_is_not_mistaken_for_a_cycle(console, pages, d_when):
    """d needs a and b, and b needs a: a diamond, not a cycle. The backend
    accepts it and emits --d, so the page must show and send d too."""
    tool, detail = _conditional_tool([("a", {"enabled": True}), ("b", {"a": True}), ("d", d_when)])
    session, _ = console
    page, sent = pages(session, "conditions", "Conditions", detail)
    assert _visible(page, "d")
    params = _preview(page, sent)
    assert params == {"enabled": True, "a": True, "b": True, "d": True}
    assert build_argv(tool, params) == ["-m", "scripts.fixture", "--enabled", "--a", "--b", "--d"]
    page.uncheck("#tool-a")                 # a off switches off b, and d with it
    assert not _visible(page, "b") and not _visible(page, "d")
    assert _preview(page, sent) == {"enabled": True, "a": False}


def test_a_condition_cycle_reads_as_switched_off_rather_than_hanging(console, pages):
    """The loader checks names and value types, not cycles, so this schema
    loads. The page must still render, with both settings off and unsent."""
    _, detail = _conditional_tool([("p", {"q": True}), ("q", {"p": True})])
    session, _ = console
    page, sent = pages(session, "conditions", "Conditions", detail)
    assert not _visible(page, "p") and not _visible(page, "q")
    assert _preview(page, sent) == {"enabled": True}


def test_the_watch_folder_is_shown_as_text_and_never_sent_back(watcher_page):
    """The preview's watch_folder (contract #244) is display-only: rendered as
    text even when it looks like markup, and absent from the run request,
    which Start answers by rebuilding the root binding itself."""
    page, _ = watcher_page
    folder = "C:\\Comics\\<b>Intake</b>"
    page.unroute("**/api/tools/watcher/preview")
    page.route("**/api/tools/watcher/preview", lambda route: _json(route, {
        "seal_digest": "1" * 64, "display": "fixture", "dry_run": False, "readonly": False,
        "effects": ["service"], "stop": STOP, "watch_folder": folder}))
    runs = []

    def run(route):
        runs.append(route.request.post_data_json)
        _json(route, {"error": "CONFIRMATION_REQUIRED", "message": "fixture refusal", "details": {}}, status=409)
    page.route("**/api/tools/watcher/runs", run)
    page.click("#tool-preview")
    expect(page.locator("#tool-watch-folder")).to_have_text(folder, timeout=SERVER_WORK_MS)
    expect(page.locator("#tool-watch-folder-row")).to_be_visible()
    assert page.locator("#tool-watch-folder b").count() == 0
    page.check("#tool-confirm")
    page.click("#tool-run")
    expect(page.locator("#tools")).to_have_attribute("aria-busy", "false", timeout=SERVER_WORK_MS)
    assert len(runs) == 1 and set(runs[0]) == {"params", "seal_digest", "confirm_normal_run"}
    assert "watch_folder" not in runs[0]["params"]


@pytest.mark.parametrize("status,code,said", [
    (409, "WATCHER_RUNNING", "The job was not started."),
    (409, "JOB_UNCERTAIN", "The job was not started."),
    (409, "INCOMPATIBLE", "The job was not started."),
    (409, "LAUNCH_ENVIRONMENT", "The job was not started."),
    (409, "CONFIRMATION_REQUIRED", "The job was not started."),
    (409, "PREVIEW_STALE", "Preview again before running."),
    (503, "TOOL_UNAVAILABLE", "Job state unknown."),
])
def test_a_start_refusal_spends_the_preview_and_is_never_resubmitted(watcher_page, status, code, said):
    """The contract's split Start refusals (M6b "HTTP and form contract"). A
    409 is a refusal before admission, so it reads as not started. A 503 may
    follow an admission or spawn, so it must not claim the job never existed.
    Either way the preview is spent: a second click, even one dispatched past
    the disabled button, sends nothing, because a second Start could admit a
    second watcher."""
    page, sent = watcher_page
    runs = []

    def run(route):
        runs.append(route.request.post_data_json)
        _json(route, {"error": code, "message": f"fixture {code}", "details": {}}, status=status)
    page.route("**/api/tools/watcher/runs", run)
    _preview(page, sent)
    page.check("#tool-confirm")
    page.click("#tool-run")
    expect(page.locator("#tools")).to_have_attribute("aria-busy", "false", timeout=SERVER_WORK_MS)
    expect(page.locator("#tools-status")).to_have_text(said)
    if status >= 500:
        expect(page.locator("#tools-notice")).to_contain_text("may or may not have started")
    else:
        expect(page.locator("#tools-notice")).to_have_text(f"fixture {code}")
    expect(page.locator("#tool-run")).to_be_disabled()
    expect(page.locator("#tool-preview-panel")).to_be_hidden()
    page.dispatch_event("#tool-run", "click")
    expect(page.locator("#tools")).to_have_attribute("aria-busy", "false", timeout=SERVER_WORK_MS)
    assert len(runs) == 1 and runs[0]["confirm_normal_run"] is True


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_preview_only_watcher_previews_but_never_offers_or_sends_a_run(console, pages, dry_run):
    """A catalogue may mark a tool previewable but not launchable. The page
    must show the full preview, including
    the folder and the stop limitation, but offer nothing to confirm, keep Run
    disabled, and send no run request even for a click dispatched past the
    disabled button. The watcher's preview always writes; the dry-run case is
    there because a dry run needs no confirmation, so only the launchable
    check keeps Run disabled for it."""
    session, _ = console
    page, sent = pages(session, "watcher", "CBZ Watcher", launchable=False)
    page.unroute("**/api/tools/watcher/preview")

    def preview(route):
        sent.append(route.request.post_data_json["params"])
        _json(route, {"seal_digest": "2" * 64, "display": "python -m scripts.cbz_watcher (fixture)",
                      "dry_run": dry_run, "readonly": dry_run, "effects": ["service"], "stop": STOP,
                      "watch_folder": "C:\\Comics\\Intake"})
    page.route("**/api/tools/watcher/preview", preview)
    runs = []
    page.route("**/api/tools/watcher/runs", lambda route: (runs.append(1), _json(
        route, {"error": "UNKNOWN_TOOL", "message": "fixture", "details": {}}, status=404)))
    _preview(page, sent)
    expect(page.locator("#tool-preview-panel")).to_be_visible()
    expect(page.locator("#tool-command")).to_have_text("python -m scripts.cbz_watcher (fixture)")
    expect(page.locator("#tool-watch-folder")).to_have_text("C:\\Comics\\Intake")
    if not dry_run:
        expect(page.locator("#tool-stop")).to_contain_text(STOP["reason"])
    expect(page.locator("#tools-status")).to_have_text(
        "Preview ready. Starting this tool from the console isn't available yet.")
    expect(page.locator("#tool-confirm-row")).to_be_hidden()
    expect(page.locator("#tool-run")).to_be_disabled()
    page.dispatch_event("#tool-run", "click")
    expect(page.locator("#tools")).to_have_attribute("aria-busy", "false", timeout=SERVER_WORK_MS)
    expect(page.locator("#tool-preview-panel")).to_be_visible()   # not spent: nothing was sent
    assert runs == []


@pytest.fixture
def real_start_console(tmp_path, monkeypatch, registry_fixture):
    """Real routes, registry, fresh observer, supervisor and private ledger.

    Only native scan/mutex evidence and runner spawn are replaced. No watcher
    or detached process is launched; the helper reads only the fixture repo.
    """
    import threading
    from functools import partial
    from comic_automation.web.server import _Handler, _Server
    from comic_automation.web import state_dir as sd, watcher_observer as w
    from comic_automation.web.jobs import supervisor as s
    from comic_automation.web.registry_bindings import RegistryBindings
    from comic_automation.web.watcher_mutex import MutexEvidence
    from comic_automation.web.watcher_process import ScanEvidence
    from web_support import make_app, private_dir
    reg, obs, source, *_ = registry_fixture
    monkeypatch.setattr(sd, 'watcher_watch_folder', lambda: None)
    state = sd.open_state_dir(private_dir(tmp_path / 'state'), environ={})
    evidence, scans, births = ['clear'], [], []
    def scan(*args):
        scans.append(evidence[0])
        return ScanEvidence(evidence[0], 123 if evidence[0] == 'definite' else None)
    obs.operation = partial(w.observe, scanner=scan, mutex_probe=lambda root: MutexEvidence('absent'))
    binding = RegistryBindings(reg, obs)
    jobs = s.Supervisor(state, verifier=binding.verify, watcher_start_observer=obs)
    monkeypatch.setattr(s, 'parent_job_membership', lambda: False)
    monkeypatch.setattr(jobs, '_spawn', lambda row: births.append(row))
    jobs.start()
    (tmp_path / 'app').mkdir()
    app = make_app(tmp_path / 'app')
    app.tools, app.watcher, app.jobs = reg, obs, jobs
    server = _Server(('127.0.0.1', 0), _Handler); server.set_app(app)
    app.port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, name='test-console', daemon=True)
    thread.start()
    try:
        yield dict(session={'port': app.port, 'launcher_secret': app.secrets.launcher_secret},
                   source=source, evidence=evidence, scans=scans, births=births, jobs=jobs, observer=obs)
    finally:
        server.shutdown(); server.server_close(); thread.join(10)
        if not jobs.close(): jobs.wait_closed()
        state.close()


@pytest.mark.skipif(os.name != 'nt', reason='Windows native helper and private-ledger fixture')
@pytest.mark.parametrize('mode', ['clear', 'definite', 'unknown'])
def test_real_catalogue_preview_and_start_use_confirmation_and_fresh_admission(browser, real_start_console, mode):
    """No routed catalogue, detail, preview or Start. Only card reads are routed.

    A cached clear status cannot authorize Start after native evidence changes.
    The real supervisor commits exactly one temporary job only in the clear case.
    """
    from comic_automation.database import dal
    fixture = real_start_console
    assert fixture['observer'].get()['state'] == 'stopped'
    assert fixture['scans'] == ['clear']
    page = browser.new_context(viewport={'width': 1280, 'height': 1000}).new_page()
    status_replies, runs = [], []
    page.on('response', lambda r: status_replies.append(r) if r.url.endswith('/api/watcher') else None)
    page.on('request', lambda r: runs.append(r.post_data_json) if r.url.endswith('/api/tools/watcher/runs') else None)
    page.route('**/api/watcher', lambda route: _json(route, STATUS))
    page.route('**/api/jobs*', lambda route: _json(route, {'jobs': [], 'next': None}))
    page.goto(_login_url(fixture['session']))
    expect(page.locator('#tool-title')).to_have_text('CBZ Watcher', timeout=SERVER_WORK_MS)
    assert page.eval_on_selector_all('#tool-pick option', '(os) => os.map((o) => o.value)') == ['watcher']
    with page.expect_response(lambda r: r.url.endswith('/api/tools/watcher/preview')) as preview_reply:
        page.click('#tool-preview')
    preview = preview_reply.value.json()
    assert preview_reply.value.status == 200
    expect(page.locator('#tool-preview-panel')).to_be_visible(timeout=SERVER_WORK_MS)
    expect(page.locator('#tool-watch-folder')).to_have_text(str(fixture['source'].parents[2] / 'intake'))
    expect(page.locator('#tool-stop')).to_contain_text('Stop CBZ Console')
    expect(page.locator('#tool-confirm-row')).to_be_visible()
    expect(page.locator('#tool-run')).to_be_disabled()
    fixture['evidence'][0] = mode
    page.check('#tool-confirm')
    expect(page.locator('#tool-run')).to_be_enabled()
    with page.expect_response(lambda r: r.url.endswith('/api/tools/watcher/runs')) as run_reply:
        page.click('#tool-run')
    reply = run_reply.value
    expect(page.locator('#tools')).to_have_attribute('aria-busy', 'false', timeout=SERVER_WORK_MS)
    assert reply.status == (202 if mode == 'clear' else 409), reply.text()
    assert len(runs) == 1
    assert runs[0] == dict(params=preview_reply.value.request.post_data_json['params'],
                           seal_digest=preview['seal_digest'], confirm_normal_run=True)
    expect(page.locator('#tool-run')).to_be_disabled()
    page.dispatch_event('#tool-run', 'click')
    expect(page.locator('#tools')).to_have_attribute('aria-busy', 'false', timeout=SERVER_WORK_MS)
    assert len(runs) == 1
    with dal.connection_scope(fixture['jobs'].store.database, readonly=True) as db:
        rows = db.execute('SELECT * FROM jobs').fetchall()
    assert len(rows) == len(fixture['births']) == (1 if mode == 'clear' else 0)
    assert fixture['scans'] == ['clear', mode]
    if mode == 'clear':
        assert rows[0]['tool_id'] == 'watcher' and rows[0]['state'] == 'admitted'
        assert reply.json()['job_id'] == rows[0]['job_id']
    else:
        assert reply.json()['error'] == 'WATCHER_RUNNING'
        expect(page.locator('#tools-status')).to_have_text('The job was not started.')
    assert status_replies and all(r.headers.get(MARK) == '1' for r in status_replies)


def test_a_tool_neither_launchable_nor_previewable_is_not_offered(console, browser):
    """The page lists a tool only when the server says it can at least be previewed."""
    session, _ = console
    page = browser.new_context().new_page()
    page.route("**/api/watcher", lambda route: _json(route, STATUS))
    page.route("**/api/tools", lambda route: _json(route, {"tools": [
        {"id": "watcher", "label": "CBZ Watcher", "domain": "test", "kind": "service", "effects": "service",
         "dry_run_supported": False, "launchable": False, "previewable": False}]}))
    page.goto(_login_url(session))
    expect(page.locator("#tools-status")).to_have_text("No tools can be run from the console yet.",
                                                       timeout=SERVER_WORK_MS)
    expect(page.locator("#tool-form")).to_be_hidden()


def test_a_preview_without_a_watch_folder_shows_no_folder_line(console, pages):
    """Maintenance (and any other tool) previews carry no watch_folder."""
    _, detail = _conditional_tool([])
    session, _ = console
    page, sent = pages(session, "conditions", "Conditions", detail)
    _preview(page, sent)
    expect(page.locator("#tool-command")).to_have_text("python -m conditions (fixture)")
    assert not page.locator("#tool-watch-folder-row").is_visible()
