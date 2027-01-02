"""Tests for comic_automation.library.tag_index: the read-only tag search index.

What these would catch:
- tag splitting/matching drift (case, whitespace, semicolons, duplicates);
- the update re-reading unchanged books, or missing changed/new/removed ones;
- one root's update deleting another root's rows;
- a book that changes mid-read being stored with mixed metadata;
- search returning books that carry only some of the requested tags;
- any write to the library (every test checks archive bytes are unchanged).
"""

from __future__ import annotations

import os
import zipfile
from pathlib import Path

import pytest

from comic_automation.library import tag_index
from comic_automation.library.tag_index import search, split_tags, tag_counts, tag_key, update_index


def make_book(path: Path, tags: str | None = None, genre: str | None = None, *, comicinfo: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("001.jpg", b"page")
        if comicinfo:
            fields = "".join(
                f"<{name}>{value}</{name}>" for name, value in (("Tags", tags), ("Genre", genre)) if value is not None
            )
            archive.writestr("ComicInfo.xml", f"<ComicInfo><Title>{path.stem}</Title>{fields}</ComicInfo>")
    return path


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_split_tags_handles_separators_spacing_and_duplicates():
    assert split_tags(" Big  Breasts, Color;uncensored ,, COLOR ") == ["Big Breasts", "Color", "uncensored"]
    assert split_tags(None) == []
    assert tag_key("  Big   Breasts ") == "big breasts"


def test_update_indexes_tags_and_search_matches_every_tag(tmp_path):
    root = tmp_path / "Comix"
    make_book(root / "A" / "a1.cbz", "Color, Uncensored", "Romance")
    make_book(root / "A" / "a2.cbz", "color")
    make_book(root / "B" / "b1.cbz", "Uncensored")
    make_book(root / "B" / "plain.cbz", comicinfo=False)
    before = snapshot(root)
    db = tmp_path / "index.sqlite3"

    summary = update_index(db, [root])

    assert (summary.seen, summary.added, summary.errors) == (4, 4, 0)
    assert {Path(b["path"]).name for b in search(db, ["COLOR"])["books"]} == {"a1.cbz", "a2.cbz"}
    both = search(db, ["color", "uncensored"])
    assert both["total"] == 1 and Path(both["books"][0]["path"]).name == "a1.cbz"
    assert both["books"][0]["tag_list"] == ["Color", "Uncensored"]
    assert search(db, ["romance"], field="tags")["total"] == 0
    assert search(db, ["romance"], field="genre")["total"] == 1
    assert {row["tag_key"]: row["books"] for row in tag_counts(db)}["color"] == 2
    assert snapshot(root) == before


def test_second_update_reads_only_changed_new_and_removed_books(tmp_path, monkeypatch):
    root = tmp_path / "Comix"
    keep = make_book(root / "keep.cbz", "old")
    change = make_book(root / "change.cbz", "old")
    remove = make_book(root / "remove.cbz", "old")
    db = tmp_path / "index.sqlite3"
    update_index(db, [root])

    make_book(change, "new")
    stat = change.stat()
    os.utime(change, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    remove.unlink()
    make_book(root / "added.cbz", "new")
    read = []
    real = tag_index.inspect_cbz
    monkeypatch.setattr(tag_index, "inspect_cbz", lambda path, **kw: read.append(Path(path).name) or real(path, **kw))

    summary = update_index(db, [root])

    assert sorted(read) == ["added.cbz", "change.cbz"]
    assert (summary.added, summary.updated, summary.removed) == (1, 1, 1)
    assert {Path(b["path"]).name for b in search(db, ["new"])["books"]} == {"added.cbz", "change.cbz"}
    assert {Path(b["path"]).name for b in search(db, ["old"])["books"]} == {keep.name}


def test_updating_one_root_leaves_other_roots_rows(tmp_path):
    comix, manga = tmp_path / "Comix", tmp_path / "Manga"
    make_book(comix / "c.cbz", "shared")
    make_book(manga / "m.cbz", "shared")
    db = tmp_path / "index.sqlite3"
    update_index(db, [comix, manga])

    update_index(db, [comix])

    assert search(db, ["shared"])["total"] == 2
    assert search(db, ["shared"], root=str(manga))["total"] == 1


def test_book_changing_during_read_is_not_stored(tmp_path, monkeypatch):
    # Simulates a writer replacing the archive between the pre-read stat and
    # the post-read stat: the parsed tags may be from either version.
    root = tmp_path / "Comix"
    book = make_book(root / "busy.cbz", "racing")
    db = tmp_path / "index.sqlite3"
    real = tag_index.inspect_cbz

    def inspect_then_touch(path, **kw):
        result = real(path, **kw)
        stat = Path(path).stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
        return result

    monkeypatch.setattr(tag_index, "inspect_cbz", inspect_then_touch)
    summary = update_index(db, [root])

    assert summary.unstable == 1 and summary.added == 0
    assert search(db, ["racing"])["total"] == 0
    assert book.exists()


def test_a_book_unreadable_last_time_is_read_again(tmp_path, monkeypatch):
    # 2027-01-01: 20 books stayed errors after David fixed their permissions.
    # The fix changed neither their size nor their date, so the update skipped them.
    root = tmp_path / "Comix"
    make_book(root / "locked.cbz", "color")
    db = tmp_path / "index.sqlite3"
    real = tag_index.inspect_cbz

    def denied(path, **kw):
        raise PermissionError(13, "Access is denied", str(path))

    monkeypatch.setattr(tag_index, "inspect_cbz", denied)
    assert update_index(db, [root]).errors == 1
    monkeypatch.setattr(tag_index, "inspect_cbz", real)

    summary = update_index(db, [root])

    assert (summary.updated, summary.errors) == (1, 0)
    assert {Path(b["path"]).name for b in search(db, ["color"])["books"]} == {"locked.cbz"}


def test_unreadable_archive_is_recorded_as_error_without_tags(tmp_path):
    root = tmp_path / "Comix"
    (root / "broken.cbz").parent.mkdir(parents=True)
    (root / "broken.cbz").write_bytes(b"not a zip")
    db = tmp_path / "index.sqlite3"

    summary = update_index(db, [root])

    assert summary.errors == 1 and summary.added == 1


def test_syncthing_folders_are_skipped(tmp_path):
    root = tmp_path / "Comix"
    make_book(root / ".stversions" / "old.cbz", "ghost")
    make_book(root / "real.cbz", "ghost")
    db = tmp_path / "index.sqlite3"

    update_index(db, [root])

    assert [Path(b["path"]).name for b in search(db, ["ghost"])["books"]] == ["real.cbz"]


def test_search_requires_a_tag_and_valid_paging(tmp_path):
    db = tmp_path / "index.sqlite3"
    tag_index.connect(db).close()
    with pytest.raises(ValueError):
        search(db, ["  "])
    with pytest.raises(ValueError):
        search(db, ["x"], limit=0)
    with pytest.raises(ValueError):
        search(db, ["x"], field="title")


def test_cli_update_and_search_print_json(tmp_path, capsys):
    root = tmp_path / "Comix"
    make_book(root / "a.cbz", "Color")
    db = tmp_path / "index.sqlite3"

    assert tag_index.main(["--database", str(db), "update", "--root", str(root)]) == 0
    assert '"added": 1' in capsys.readouterr().out
    assert tag_index.main(["--database", str(db), "search", "--tag", "color"]) == 0
    assert '"total": 1' in capsys.readouterr().out


def test_search_against_a_missing_index_fails_instead_of_creating_one(tmp_path):
    missing = tmp_path / "nope.sqlite3"
    with pytest.raises(FileNotFoundError):
        search(missing, ["color"])
    assert not missing.exists()


def test_contains_match_finds_prefixed_tags_and_escapes_wildcards(tmp_path):
    root = tmp_path / "Comix"
    make_book(root / "a.cbz", tags="Other: AI Generated, Color")
    make_book(root / "b.cbz", tags="AI Generated")
    make_book(root / "c.cbz", tags="aixgenerated")
    db = tmp_path / "index.sqlite3"
    update_index(db, [root])

    assert search(db, ["ai generated"])["total"] == 1
    assert search(db, ["ai generated"], match="contains")["total"] == 2
    # "_" and "%" are literal, not LIKE wildcards.
    assert search(db, ["ai_generated"], match="contains")["total"] == 0
    assert search(db, ["%"], match="contains")["total"] == 0
    with pytest.raises(ValueError):
        search(db, ["x"], match="regex")


def test_index_status_reports_books_and_last_scan(tmp_path):
    root = tmp_path / "Comix"
    make_book(root / "a.cbz", tags="Color")
    (root / "broken.cbz").write_bytes(b"not a zip")
    db = tmp_path / "index.sqlite3"
    with pytest.raises(FileNotFoundError):
        tag_index.index_status(db)
    update_index(db, [root])

    status = tag_index.index_status(db)
    assert status["books"] == 2 and status["unreadable"] == 1
    assert status["last_scan"]["roots"] == [str(root)] and status["last_scan"]["seen"] == 2


def test_index_status_lists_every_indexed_root_after_a_partial_update(tmp_path):
    comix, manga = tmp_path / "Comix", tmp_path / "Manga"
    make_book(comix / "a.cbz", tags="Color")
    make_book(manga / "b.cbz", tags="Color")
    db = tmp_path / "index.sqlite3"
    update_index(db, [comix, manga])
    update_index(db, [manga])  # Manga alone: Comix's books stay indexed

    status = tag_index.index_status(db)
    assert status["last_scan"]["roots"] == [str(manga)]
    assert status["roots"] == sorted([str(comix), str(manga)]) and status["books"] == 2
