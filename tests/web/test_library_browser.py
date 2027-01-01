"""The library tag search card in the installed Edge, against a real server.

Proves what the route tests can't: the card finds the index, a search shows
the matching books and their count, paging moves through them, a series
name carrying markup is shown as text, and the plan box writes commands the
command line accepts. Skipped without Playwright or Edge.
"""
from __future__ import annotations

import json
import shlex
import zipfile
from xml.sax.saxutils import escape

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from comic_automation.library import tag_edit  # noqa: E402
from comic_automation.library.tag_index import update_index  # noqa: E402
from test_web_browser_smoke import _login_url, browser  # noqa: E402,F401  (shared Edge fixture)
from test_web_server import _reap, _start, _wait_for_session  # noqa: E402
from web_support import private_dir  # noqa: E402


def _book(path, tags, series=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    series = escape(series or path.stem)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("001.jpg", b"page")
        archive.writestr("ComicInfo.xml", f"<ComicInfo><Series>{series}</Series><Tags>{tags}</Tags></ComicInfo>")


@pytest.fixture
def library_console(tmp_path):
    comix = tmp_path / "Comix"
    for n in range(105):
        _book(comix / f"Series {n:03}.cbz", "Color, Other: AI Generated" if n % 2 else "Color")
    _book(comix / "!markup.cbz", "Color", series="<b>bold</b>")
    quarantine = tmp_path / "Quarantine"
    quarantine.mkdir()
    state = private_dir(tmp_path / "web-console",
                        f"[paths]\nlibrary = ['{comix}']\nquarantine = ['{quarantine}']\n")
    update_index(state / "library" / "tag_index.sqlite3", [comix])
    proc = _start(state)
    try:
        yield {**_wait_for_session(state, proc), "comix": str(comix), "quarantine": str(quarantine)}
    finally:
        _reap(proc)


def test_search_shows_counts_pages_and_plain_text_names(library_console, browser):  # noqa: F811
    page = browser.new_context().new_page()
    page.goto(_login_url(library_console))
    expect = sync_api.expect
    expect(page.locator("#library-status")).to_contain_text("106 books indexed")

    page.fill("#library-tags", "color")
    page.click("#library-search")
    expect(page.locator("#library-count")).to_have_text("106 books match. Showing 1-100.")
    expect(page.locator("#library-rows tr")).to_have_count(100)
    # "!" sorts before letters, so the markup-named book is first, shown as text.
    first = page.locator("#library-rows tr").first.locator("td").nth(1)
    expect(first).to_have_text("<b>bold</b>")
    assert page.locator("#library-rows b").count() == 0

    page.click("#library-next")
    expect(page.locator("#library-count")).to_have_text("106 books match. Showing 101-106.")
    expect(page.locator("#library-next")).to_be_disabled()

    # The plan box writes the exact command for this search, nothing more.
    command = page.locator("#library-plan-command")
    expect(command).to_contain_text('--tag "color" --match exact --action quarantine --destination '
                                    f'"{library_console["quarantine"]}\\tag-color-')
    expect(command).to_contain_text('--mirror-root "F:\\comics-backup"')
    page.fill("#library-plan-mirror", "")
    expect(command).to_contain_text("--no-mirror")
    page.select_option("#library-plan-action", "move")
    expect(command).to_contain_text(f'--action move --destination "{library_console["comix"]}"')

    page.select_option("#library-match", "contains")
    page.fill("#library-tags", "ai generated")
    page.click("#library-search")
    expect(page.locator("#library-count")).to_have_text("52 books match. Showing 1-52.")


def test_plan_box_writes_a_tag_edit_command_that_plans(library_console, browser, capsys):  # noqa: F811
    page = browser.new_context().new_page()
    page.goto(_login_url(library_console))
    expect = sync_api.expect
    expect(page.locator("#library-status")).to_contain_text("106 books indexed")
    page.fill("#library-tags", "color")
    page.click("#library-search")
    expect(page.locator("#library-count")).to_have_text("106 books match. Showing 1-100.")

    command = page.locator("#library-plan-command")
    page.select_option("#library-plan-action", "add")
    expect(page.locator("#library-plan-mirror-row")).to_be_hidden()
    expect(page.locator("#library-plan-new-tag-row")).to_be_hidden()
    expect(command).to_have_text("Enter the tag to add.")
    page.fill("#library-plan-tag", "Full Color")
    expect(command).to_contain_text('tag_edit plan --index "')
    expect(command).to_contain_text('--tag "color" --match exact --add "Full Color" --field tags --out "')
    page.fill("#library-plan-tag", "a, b")
    expect(command).to_contain_text("can't contain a comma")

    page.fill("#library-plan-tag", "")
    page.select_option("#library-plan-action", "rename")
    expect(page.locator("#library-plan-tag")).to_have_value("color")  # the searched tag
    expect(command).to_have_text("Enter the tag to rename and its new name.")
    page.fill("#library-plan-new-tag", "Colour")
    expect(command).to_contain_text('--rename "color" "Colour" --field tags --out "')

    # The written command runs as is and plans every match.
    words = [w[1:-1] if w.startswith('"') else w for w in shlex.split(command.text_content(), posix=False)]
    assert words[:3] == ["python", "-m", "comic_automation.library.tag_edit"]
    assert tag_edit.main(words[3:]) == 0
    assert json.loads(capsys.readouterr().out)["books"] == 106


@pytest.fixture
def two_library_console(tmp_path):
    comix, manga = tmp_path / "Comix", tmp_path / "Manga"
    _book(comix / "a.cbz", "Color")
    _book(comix / "b.cbz", "Color")
    _book(manga / "c.cbz", "Color")
    state = private_dir(tmp_path / "web-console", f"[paths]\nlibrary = ['{comix}', '{manga}']\n")
    database = state / "library" / "tag_index.sqlite3"
    update_index(database, [comix, manga])
    update_index(database, [manga])  # Manga alone: Comix's books stay indexed
    proc = _start(state)
    try:
        yield _wait_for_session(state, proc), comix, manga
    finally:
        _reap(proc)


def test_library_choices_keep_a_root_the_last_update_skipped(two_library_console, browser):  # noqa: F811
    session, comix, manga = two_library_console
    page = browser.new_context().new_page()
    page.goto(_login_url(session))
    expect = sync_api.expect
    expect(page.locator("#library-status")).to_contain_text("3 books indexed")
    expect(page.locator("#library-root option")).to_have_text(
        ["All indexed libraries", *sorted([str(comix), str(manga)])])

    page.select_option("#library-root", str(comix))
    page.fill("#library-tags", "color")
    page.click("#library-search")
    expect(page.locator("#library-count")).to_have_text("2 books match. Showing 1-2.")
