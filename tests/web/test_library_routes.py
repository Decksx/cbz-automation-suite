"""Library tag search routes: read-only, behind the console's session gate.

What these would catch:
- the routes answering without a signed-in session;
- a state-changing method being accepted on a read-only family;
- a missing index being created (or a 500) instead of a clear 404 with the
  command that builds it;
- a ``root`` outside the configured libraries being searched;
- unbounded queries (too many tags, an oversized page);
- the build command naming a configured library that no longer exists.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from comic_automation.library.tag_index import update_index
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
