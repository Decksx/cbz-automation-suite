"""The watcher's settings form in installed Edge, against fixture routes (M6b contract §HTTP and form).

The watcher isn't launchable yet (SUPPORTED_TOOLS), so the tool list and the
preview answer are routed: the list offers the watcher, and each preview body
is recorded and answered with a fixture. The schema and defaults come from the
real server, so the form is built from the reviewed watcher.json. No request
here can admit a job; there is no Start control yet.

What these tests pin is what the form SENDS, because the server is strict about
it: a value for a switched-off setting is refused, an explicit empty stage list
is refused, and stages are read in order and stop at the first empty one. Every
recorded body is also resolved by the real argv builder, and the default form
is compared with Tk's own command for its defaults.
"""
import json

import pytest

from comic_automation.web.argv import build_argv, resolve_params
from comic_automation.web.tool_schema import load_registry
from test_web_browser_smoke import browser, _login_url  # noqa: F401
from test_web_tools_browser import console, SERVER_WORK_MS  # noqa: F401
from test_web_watcher_schema import _tk_command

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

TOOL = load_registry()["watcher"]
STOP = {"mode": "wait", "gate": "M6c-owned-graceful-stop",
        "reason": TOOL.raw["stop"]["reason"]}


def _watcher_page(browser, session):
    """Open the console with the watcher offered as the only tool. Its detail
    (schema and defaults) is the real server's; only the list is routed."""
    page = browser.new_context(viewport={"width": 1280, "height": 1000}).new_page()
    listing = {"tools": [{"id": "watcher", "label": "CBZ Watcher", "domain": "watcher", "kind": "service",
                          "effects": "service", "dry_run_supported": False, "launchable": True}]}
    page.route("**/api/tools", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps(listing)))
    sent = []

    def preview(route):
        sent.append(route.request.post_data_json["params"])
        route.fulfill(status=200, content_type="application/json", body=json.dumps({
            "seal_digest": "0" * 64, "display": "python -m scripts.cbz_watcher (fixture)",
            "dry_run": False, "readonly": False, "effects": ["service"], "stop": STOP}))
    page.route("**/api/tools/watcher/preview", preview)
    page.goto(_login_url(session))
    expect(page.locator("#tool-title")).to_have_text("CBZ Watcher", timeout=SERVER_WORK_MS)
    return page, sent


def _preview(page, sent):
    before = len(sent)
    page.click("#tool-preview")
    expect(page.locator("#tools")).to_have_attribute("aria-busy", "false", timeout=SERVER_WORK_MS)
    assert len(sent) == before + 1
    return sent[-1]


def _visible(page, key):
    return page.locator(f"#tool-{key}").is_visible()


def test_the_default_form_sends_tks_default_command(console, browser):
    session, _ = console
    page, sent = _watcher_page(browser, session)
    # Resolver on by default, so its options show; decensor off, so its don't.
    assert _visible(page, "resolver_threshold") and _visible(page, "resolver_comix_root")
    assert not _visible(page, "ai_decensor_models") and not _visible(page, "ai_decensor_archive_dir")
    params = _preview(page, sent)
    assert params == {"series_resolver": True, "resolver_comix_root": "", "resolver_manga_root": "",
                      "resolver_quarantine_root": "", "resolver_threshold": 0.95, "resolver_refresh": False,
                      "resolver_normalize_apostrophes": False, "ai_decensor": False}
    assert build_argv(TOOL, params) == _tk_command(resolve_params(TOOL, {}))[1:]
    # The preview states the stop limitation, including that closing the console doesn't stop it.
    expect(page.locator("#tool-stop")).to_contain_text("Closing the console doesn't stop it either.")


def test_switched_off_settings_are_hidden_and_never_sent(console, browser):
    session, _ = console
    page, sent = _watcher_page(browser, session)
    page.check("#tool-ai_decensor")
    page.uncheck("#tool-series_resolver")
    assert not _visible(page, "resolver_threshold") and _visible(page, "ai_decensor_models")
    expect(page.locator("#tool-ai_decensor_models-1")).to_have_value("black_bars")
    page.select_option("#tool-ai_decensor_models-2", "mosaic")
    params = _preview(page, sent)
    assert params == {"series_resolver": False, "ai_decensor": True,
                      "ai_decensor_models": ["black_bars", "mosaic"],
                      "ai_decensor_archive_dir": "", "ai_decensor_reprocess": False}
    assert build_argv(TOOL, params)[-4:] == ["--ai-decensor-model", "black_bars",
                                             "--ai-decensor-model", "mosaic"]


def test_a_hidden_group_comes_back_with_the_values_left_in_it(console, browser):
    session, _ = console
    page, sent = _watcher_page(browser, session)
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
def test_stages_are_read_in_order_and_stop_at_the_first_empty_one(console, browser, picks, expected):
    session, _ = console
    page, sent = _watcher_page(browser, session)
    page.check("#tool-ai_decensor")
    for slot, pick in enumerate(picks, start=1):
        page.select_option(f"#tool-ai_decensor_models-{slot}", pick)
    params = _preview(page, sent)
    if expected is None:
        assert "ai_decensor_models" not in params
        # Left out means the server's default, never the explicit [] it refuses.
        assert build_argv(TOOL, params)[-2:] == ["--ai-decensor-model", "black_bars"]
    else:
        assert params["ai_decensor_models"] == expected
        build_argv(TOOL, params)


def test_a_repeated_stage_is_sent_as_picked_and_the_refusal_lands_on_the_stages(console, browser):
    """The page doesn't de-duplicate (Tk does, silently): the server refuses a
    repeat, and that refusal is shown beside the stage pickers."""
    session, _ = console
    page, _ = _watcher_page(browser, session)
    page.unroute("**/api/tools/watcher/preview")
    page.route("**/api/tools/watcher/preview", lambda route: route.fulfill(
        status=422, content_type="application/json", body=json.dumps({
            "error": "INVALID_PARAMETERS", "message": "Check the highlighted settings.",
            "details": {"errors": [{"key": "ai_decensor_models", "code": "INVALID_PARAMETERS"}]}})))
    page.check("#tool-ai_decensor")
    page.select_option("#tool-ai_decensor_models-2", "black_bars")
    page.click("#tool-preview")
    expect(page.locator("#tool-ai_decensor_models-error")).to_be_visible(timeout=SERVER_WORK_MS)
    expect(page.locator("#tool-ai_decensor_models")).to_have_attribute("aria-invalid", "true")
    expect(page.locator("#tool-ai_decensor_models-1")).to_be_focused()
