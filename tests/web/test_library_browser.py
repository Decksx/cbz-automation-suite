"""The library tag search card in the installed Edge, against a real server.

Proves what the route tests can't: the card finds the index, a search shows
the matching books and their count, paging moves through them, a series
name carrying markup is shown as text, and the plan box writes commands the
command line accepts. Skipped without Playwright or Edge.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import zipfile
from xml.sax.saxutils import escape

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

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
    # Runs pasted anywhere, with the console's Python (see the tag edit test).
    expect(command).to_have_text(re.compile(r'^Set-Location ".+"; & ".+python\.exe" -m comic_automation\.library\.tag_bulk plan '))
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


def test_plan_box_writes_a_tag_edit_command_that_plans(library_console, browser, tmp_path):  # noqa: F811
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

    # The written command runs as is, pasted into a new PowerShell window in
    # another folder, and plans every match. A bare "python -m" didn't (2027-01-01).
    shell = shutil.which("pwsh") or shutil.which("powershell")
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONPATH", "PYTHONHOME")}
    result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", command.text_content()],
                            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["books"] == 106


def _record_runs(page, path, reply):
    """Answer one POST to ``path`` with ``reply`` and keep the request body."""
    sent = []

    def handle(route):
        sent.append(json.loads(route.request.post_data or "{}"))
        route.fulfill(status=202, json=reply)

    page.route(f"**{path}", handle)
    return sent


def test_stage_cancel_and_push_from_the_card(library_console, browser):  # noqa: F811
    page = browser.new_context().new_page()
    page.goto(_login_url(library_console))
    expect = sync_api.expect
    expect(page.locator("#library-status")).to_contain_text("106 books indexed")
    expect(page.locator("#library-changes")).to_be_hidden()  # nothing staged yet
    page.fill("#library-tags", "color")
    page.click("#library-search")
    expect(page.locator("#library-count")).to_have_text("106 books match. Showing 1-100.")

    expect(page.locator("#library-stage-row")).to_be_hidden()  # a move or quarantine isn't staged
    page.select_option("#library-plan-action", "rename")
    page.fill("#library-plan-new-tag", "Colour")
    page.click("#library-stage")
    expect(page.locator("#library-stage-status")).to_have_text("Staged for 106 books. Push when you're ready.")
    items = page.locator("#library-changes-list li")
    expect(items).to_have_count(1)
    expect(items.first).to_contain_text('Rename "color" to "Colour" in Tags: 106 books')

    items.first.get_by_role("button", name="Cancel").click()
    expect(page.locator("#library-changes")).to_be_hidden()

    page.select_option("#library-plan-action", "add")
    page.fill("#library-plan-tag", "Full Color")
    page.click("#library-stage")
    expect(items).to_have_count(1)
    expect(items.first).to_contain_text('Add "Full Color" to Tags: 106 books')

    # Push builds the real command, then starts it in the same click.
    sent = _record_runs(page, "/api/tools/tag_push/runs", {"job_id": "01TESTPUSH"})
    page.click("#library-push")
    expect(page.locator("#library-push-status")).to_have_text("Push started as job 01TESTPUSH. It's open in Jobs.")
    assert len(sent) == 1
    assert sent[0]["params"] == {"dry_run": False} and sent[0]["confirm_normal_run"] is True
    assert len(sent[0]["seal_digest"]) == 64


def test_push_stays_off_while_its_requests_are_out(library_console, browser):  # noqa: F811
    # Codex on #337: the list reload inside a push turned Push back on while
    # its preview was still out, so a second click could start a second push.
    page = browser.new_context().new_page()
    page.goto(_login_url(library_console))
    expect = sync_api.expect
    page.fill("#library-tags", "color")
    page.click("#library-search")
    expect(page.locator("#library-count")).to_have_text("106 books match. Showing 1-100.")
    page.select_option("#library-plan-action", "add")
    page.fill("#library-plan-tag", "Full Color")
    page.click("#library-stage")
    expect(page.locator("#library-push")).to_be_enabled()

    held = []
    page.route("**/api/tools/tag_push/preview", lambda route: held.append(route))
    sent = _record_runs(page, "/api/tools/tag_push/runs", {"job_id": "01TESTPUSH"})
    with page.expect_response("**/api/library/changes"):
        page.click("#library-push")
    for _ in range(50):
        if held:
            break
        page.wait_for_timeout(100)
    assert held, "the preview never went out"
    expect(page.locator("#library-push")).to_be_disabled()  # the list has reloaded; the preview is out

    held[0].continue_()
    expect(page.locator("#library-push-status")).to_have_text("Push started as job 01TESTPUSH. It's open in Jobs.")
    assert len(sent) == 1
    # Answered, so Push is back (the job store refuses a second push while one runs).
    expect(page.locator("#library-push")).to_be_enabled()


def test_the_last_push_says_when_it_needs_attention(library_console, browser):  # noqa: F811
    page = browser.new_context().new_page()
    replies = iter([
        {"pending": [], "pushes": [{"id": 3, "finished_at": "2027-01-01T03:00:00+00:00", "undone_at": None,
                                     "summary": {"attention": "its plan file P is missing"}}]},
        {"pending": [], "pushes": [{"id": 4, "finished_at": "2027-01-01T03:00:00+00:00", "undone_at": None,
                                     "summary": {"books": 2, "edited": 2, "unchanged": 0, "skipped": {},
                                                 "undo": {"attention": "1 of the books weren't restored"}}}]},
    ])
    page.route("**/api/library/changes", lambda route: route.fulfill(json=next(replies)))
    expect = sync_api.expect
    page.goto(_login_url(library_console))
    expect(page.locator("#library-last-push")).to_have_text("Push 3 needs attention: its plan file P is missing.")
    page.reload()
    expect(page.locator("#library-last-push")).to_have_text(
        "Last push (4): edited 2 of 2 books. Its undo needs attention: 1 of the books weren't restored.")


def test_a_push_running_when_the_page_loads_is_followed_to_the_end(library_console, browser):  # noqa: F811
    # Connector on #337: reloading during a push left the card on "running".
    page = browser.new_context().new_page()
    running = {"pending": [{"id": 1, "description": "Add Full Color", "books": 2, "pushing": True}],
               "pushes": [{"id": 5, "finished_at": None, "undone_at": None, "summary": None}]}
    finished = {"pending": [], "pushes": [{"id": 5, "finished_at": "2027-01-01T03:00:00+00:00", "undone_at": None,
                                           "summary": {"books": 2, "edited": 2, "unchanged": 0, "skipped": {}}}]}
    replies = [running, running]
    page.route("**/api/library/changes", lambda route: route.fulfill(json=replies.pop(0) if replies else finished))
    expect = sync_api.expect
    page.goto(_login_url(library_console))
    expect(page.locator("#library-last-push")).to_have_text("Push 5 is running.")
    expect(page.locator("#library-last-push")).to_have_text("Last push (5): edited 2 of 2 books.", timeout=20000)
    expect(page.locator("#library-changes-list li")).to_have_count(0)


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
