"""Library tag search routes: read-only, behind the console's session gate.

What these would catch:
- the routes answering without a signed-in session;
- a state-changing method being accepted on a read-only family;
- staging a tag change touching a book, or a bad change being staged;
- a missing index being created (or a 500) instead of a clear 404 with the
  command that builds it;
- a ``root`` outside the configured libraries being searched;
- unbounded queries (too many tags, an oversized page);
- the build command naming a configured library that no longer exists.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from comic_automation.library.tag_index import index_status, update_index
from comic_automation.web import library_routes
from comic_automation.web.app import ConsoleApp
from comic_automation.web.config import load_console_config
from comic_automation.web.security import SecretStore

from web_support import LABEL, PORT, call, login, post_headers, write_config


def _book(path: Path, tags: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("001.jpg", b"page")
        archive.writestr("ComicInfo.xml", f"<ComicInfo><Title>{path.stem}</Title><Tags>{tags}</Tags></ComicInfo>")


def _app(tmp_path: Path, roots: list[Path]) -> ConsoleApp:
    state = tmp_path / "state"
    state.mkdir()
    listed = ", ".join(f"'{root}'" for root in roots)
    config = load_console_config(write_config(state, f"[paths]\nlibrary = [{listed}]\n"), environ={})
    return ConsoleApp(config=config, secrets=SecretStore(operator="tester"), port=PORT,
                      started_at="2026-12-22T00:00:00+00:00", git_sha="abc123", origin_label=LABEL)


def _built(tmp_path: Path):
    comix, manga = tmp_path / "Comix", tmp_path / "Manga"
    _book(comix / "a.cbz", "Color, Other: AI Generated")
    _book(comix / "b.cbz", "Color")
    _book(manga / "c.cbz", "Color")
    app = _app(tmp_path, [comix, manga])
    database = tmp_path / "state" / "library" / "tag_index.sqlite3"
    update_index(database, [comix, manga])
    auth, csrf = login(app)
    return app, auth, csrf, comix, manga, database


def test_routes_need_a_session(tmp_path):
    app, *_ = _built(tmp_path)
    assert call(app, "GET", "/api/library/search?tag=color").status == 401


def test_search_pages_filters_by_root_and_contains(tmp_path):
    app, auth, _, comix, _, _ = _built(tmp_path)

    res = call(app, "GET", "/api/library/search?tag=color&limit=2", headers=auth)
    assert res.status == 200 and res.json["total"] == 3 and len(res.json["books"]) == 2
    res = call(app, "GET", f"/api/library/search?tag=color&root={comix}", headers=auth)
    assert res.json["total"] == 2
    res = call(app, "GET", "/api/library/search?tag=ai+generated&match=contains", headers=auth)
    assert [Path(b["path"]).name for b in res.json["books"]] == ["a.cbz"]
    assert res.headers["cache-control"] == "no-store"


def test_status_and_tag_suggestions(tmp_path):
    app, auth, *_ = _built(tmp_path)

    status = call(app, "GET", "/api/library/index", headers=auth).json
    assert status["books"] == 3 and status["last_scan"]["seen"] == 3
    tags = call(app, "GET", "/api/library/tags?prefix=co", headers=auth).json["tags"]
    assert [(t["tag"], t["books"]) for t in tags] == [("Color", 3)]


def test_status_lists_every_indexed_root_after_a_partial_update(tmp_path):
    app, auth, _, comix, manga, database = _built(tmp_path)
    update_index(database, [manga])  # Manga alone: Comix's books stay indexed

    status = call(app, "GET", "/api/library/index", headers=auth).json
    assert status["last_scan"]["roots"] == [str(manga)]
    assert set(status["roots"]) == {str(comix), str(manga)}
    res = call(app, "GET", f"/api/library/search?tag=color&root={comix}", headers=auth)
    assert res.json["total"] == 2


def test_bad_queries_are_refused(tmp_path):
    app, auth, _, _, _, _ = _built(tmp_path)
    outside = tmp_path / "Elsewhere"

    for query in ("", "tag=+", f"tag=color&root={outside}", "tag=color&limit=201",
                  "tag=color&limit=x", "tag=color&match=regex", "tag=color&field=title",
                  "&".join(["tag=t"] * 11)):
        res = call(app, "GET", f"/api/library/search?{query}", headers=auth)
        assert res.status == 422, query
        assert res.json["error"] == "INVALID_QUERY"


def test_writes_are_refused(tmp_path):
    app, auth, csrf, *_ = _built(tmp_path)
    res = call(app, "POST", "/api/library/search", headers=post_headers(auth, csrf), body={})
    assert res.status == 405


def test_stage_list_and_cancel_tag_changes(tmp_path):
    app, auth, csrf, comix, manga, _ = _built(tmp_path)
    books = {p: p.read_bytes() for p in (comix / "a.cbz", comix / "b.cbz", manga / "c.cbz")}
    post = post_headers(auth, csrf)

    res = call(app, "POST", "/api/library/changes", headers=post, body={
        "operation": "rename", "tag": "Color", "new_tag": "Colour", "field": "tags",
        "search": {"tags": ["color"], "match": "exact", "root": str(comix)}})
    assert res.status == 200 and res.json["books"] == 2
    res = call(app, "POST", "/api/library/changes", headers=post, body={"operation": "remove", "tag": "Color"})
    assert res.status == 200 and res.json["books"] == 3  # no search: every book with the tag

    listed = call(app, "GET", "/api/library/changes", headers=auth).json
    assert [(c["description"], c["books"]) for c in listed["pending"]] == [
        ('Rename "Color" to "Colour" in Tags', 2), ('Remove "Color" from Tags', 3)]
    assert listed["pushes"] == []
    assert all(path.read_bytes() == data for path, data in books.items())  # staging changes no book

    first = listed["pending"][0]["id"]
    assert call(app, "POST", f"/api/library/changes/{first}/cancel", headers=post, body={}).status == 200
    again = call(app, "POST", f"/api/library/changes/{first}/cancel", headers=post, body={})
    assert again.status == 409 and again.json["error"] == "NOT_CANCELLABLE"
    assert [c["books"] for c in call(app, "GET", "/api/library/changes", headers=auth).json["pending"]] == [3]
    assert (tmp_path / "state" / "library" / "tag_changes.sqlite3").is_file()


def test_staging_refuses_a_bad_change(tmp_path):
    app, auth, csrf, *_ = _built(tmp_path)
    post = post_headers(auth, csrf)
    for body in ({"operation": "add", "tag": "Sepia"},                        # an add needs a search
                 {"operation": "add", "tag": "a, b", "search": {"tags": ["color"]}},
                 {"operation": "remove", "tag": "Never There"},              # nothing matches
                 {"operation": "paint", "tag": "Color"}):
        res = call(app, "POST", "/api/library/changes", headers=post, body=body)
        assert res.status == 422, body
    res = call(app, "POST", "/api/library/changes", headers=post,
               body={"operation": "remove", "tag": "Color", "search": {"tags": ["color"], "root": "C:\\Elsewhere"}})
    assert res.status == 422 and res.json["message"] == "root must be one of the configured libraries"
    assert call(app, "GET", "/api/library/changes", headers=auth).json["pending"] == []
    assert call(app, "GET", "/api/library/changes/1/cancel", headers=auth).status == 405
    assert call(app, "POST", "/api/library/changes", body={"operation": "remove", "tag": "Color"}).status in (401, 403)


@pytest.mark.skipif(not (shutil.which("pwsh") or shutil.which("powershell")), reason="needs PowerShell")
def test_the_index_command_works_pasted_into_a_new_window_anywhere(tmp_path):
    # David pasted the card's command into a new PowerShell window in his home
    # folder: a bare "python -m" found Miniconda's Python and no comic_automation.
    comix = tmp_path / "Comix"
    _book(comix / "a.cbz", "Color")
    app = _app(tmp_path, [comix])
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    shell = shutil.which("pwsh") or shutil.which("powershell")
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONPATH", "PYTHONHOME")}
    result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", library_routes.build_command(app)],
                            cwd=elsewhere, env=env, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    assert index_status(library_routes.index_path(app))["books"] == 1


def test_missing_index_is_reported_not_created(tmp_path):
    comix, gone = tmp_path / "Comix", tmp_path / "Moved"
    comix.mkdir()
    app = _app(tmp_path, [comix, gone])
    auth, _ = login(app)

    for path in ("/api/library/index", "/api/library/search?tag=color", "/api/library/tags"):
        res = call(app, "GET", path, headers=auth)
        assert res.status == 404 and res.json["error"] == "INDEX_MISSING", path
        command = res.json["details"]["command"]
        assert f'--root "{comix}"' in command and str(gone) not in command
    assert not (tmp_path / "state" / "library").exists()
