"""Tests for comic_automation.library.tag_changes: stage, push, resume and undo.

What these would catch:
- staging touching a book, or an add staged with no search;
- a push rewriting a book more than once when several changes name it, or
  applying changes out of order, or to the tags a book had when staged
  rather than the ones it has now;
- a dry run writing a plan, a book or a database row;
- a push that stops partway starting over instead of resuming its plan, or a
  push whose plan went missing being replayed (not every run of changes is
  safe to repeat) instead of flagged;
- a push stopped while writing its plan wedging the queue, instead of its
  changes going back in the queue untouched;
- a book that failed once and was edited on resume still counted as skipped;
- a change staged while a push runs being swept into that push;
- cancel dropping a change a push has started on;
- undo not restoring every book, or leaving the changes marked pushed, or
  marking a push undone when a book it couldn't restore is still edited.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from comic_automation.library import tag_changes, tag_edit
from comic_automation.library.tag_bulk import Refused
from comic_automation.library.tag_changes import cancel, history, pending, push, stage, undo
from comic_automation.library.tag_index import search, update_index
from test_tag_edit import entries, make_book, read_info, tree


@pytest.fixture
def lib(tmp_path):
    comix = tmp_path / "X" / "Comix"
    books = {
        "a": make_book(comix / "A" / "1.cbz", "Color, Bigeyes"),
        "b": make_book(comix / "A" / "2.cbz", "color"),
        "c": make_book(comix / "B" / "3.cbz", "Bigeyes"),
        "d": make_book(comix / "B" / "4.cbz", "Monochrome"),
    }
    index = tmp_path / "state" / "tag_index.sqlite3"
    index.parent.mkdir()
    update_index(index, [comix])
    return {"comix": comix, "index": index, "changes": tmp_path / "state" / tag_changes.CHANGES_NAME,
            "plans": tmp_path / "state" / "plans", "tmp": tmp_path, **books}


def tags_of(path: Path) -> str | None:
    return tag_edit.field_value(read_info(path), "tags")


def do_push(lib, **kwargs):
    return push(lib["changes"], lib["index"], lib["plans"], **kwargs)


def count_rewrites(monkeypatch) -> list[str]:
    calls: list[str] = []
    real = tag_edit.rewrite_book

    def counted(path, entry_name, new_comicinfo):
        calls.append(Path(path).name)
        return real(path, entry_name, new_comicinfo)

    monkeypatch.setattr(tag_edit, "rewrite_book", counted)
    return calls


# -------------------------------------------------------------------- stage
def test_stage_records_books_and_changes_none(lib):
    before = tree(lib["tmp"] / "X")

    staged = stage(lib["changes"], lib["index"], operation="rename", tag="bigeyes", new_tag="Big Eyes")
    added = stage(lib["changes"], lib["index"], operation="add", tag="Sepia", search_tags=["color"])

    assert tree(lib["tmp"] / "X") == before
    assert (staged["books"], added["books"]) == (2, 2)
    assert [(c["description"], c["books"]) for c in pending(lib["changes"])] == [
        ('Rename "bigeyes" to "Big Eyes" in Tags', 2), ('Add "Sepia" to Tags', 2)]
    with pytest.raises(ValueError, match="needs a search"):
        stage(lib["changes"], lib["index"], operation="add", tag="Sepia")
    with pytest.raises(ValueError, match="no books match"):
        stage(lib["changes"], lib["index"], operation="remove", tag="Never There")


def test_stage_by_path_needs_an_indexed_book(lib):
    assert stage(lib["changes"], lib["index"], operation="add", tag="Sepia", paths=[str(lib["d"])])["books"] == 1
    with pytest.raises(ValueError, match="isn't in the tag index"):
        stage(lib["changes"], lib["index"], operation="add", tag="Sepia", paths=[str(lib["tmp"] / "nope.cbz")])


# --------------------------------------------------------------------- push
def test_push_rewrites_each_book_once_with_all_its_changes(lib, monkeypatch):
    pages = {key: entries(lib[key]) for key in "abcd"}
    stage(lib["changes"], lib["index"], operation="rename", tag="bigeyes", new_tag="Big Eyes")
    stage(lib["changes"], lib["index"], operation="add", tag="Sepia", search_tags=["color"])
    stage(lib["changes"], lib["index"], operation="remove", tag="Drama", field="genre", search_tags=["color"])
    stage(lib["changes"], lib["index"], operation="add", tag="Monochrome", paths=[str(lib["d"])])
    # Order matters here: the rename only finds "Sepia" after the add above.
    stage(lib["changes"], lib["index"], operation="rename", tag="Sepia", new_tag="Sepia Tone", paths=[str(lib["a"])])
    calls = count_rewrites(monkeypatch)

    result = do_push(lib)

    assert sorted(calls) == ["1.cbz", "2.cbz", "3.cbz"]  # 4.cbz already has Monochrome
    assert (result["books"], result["edited"], result["unchanged"], result["skipped"]) == (3, 3, 1, {})
    assert tags_of(lib["a"]) == "Color, Big Eyes, Sepia Tone"
    assert tags_of(lib["b"]) == "color, Sepia"
    assert tags_of(lib["c"]) == "Big Eyes"
    assert tag_edit.field_value(read_info(lib["a"]), "genre") is None
    assert all(entries(lib[key]) == pages[key] for key in "abcd")
    assert search(lib["index"], ["big eyes"])["total"] == 2
    assert pending(lib["changes"]) == []
    assert do_push(lib) == {"books": 0, "message": "nothing is pending"}
    assert history(lib["changes"])[0]["summary"]["edited"] == 3


def test_changes_apply_to_the_tags_a_book_has_now(lib):
    stage(lib["changes"], lib["index"], operation="add", tag="Sepia", paths=[str(lib["b"])])
    make_book(lib["b"], "Color, Retagged")  # changed after staging

    do_push(lib)

    assert tags_of(lib["b"]) == "Color, Retagged, Sepia"


def test_a_dry_run_writes_nothing(lib):
    stage(lib["changes"], lib["index"], operation="remove", tag="Color")
    before_books = tree(lib["tmp"] / "X")
    before_db = lib["changes"].read_bytes()

    result = do_push(lib, dry_run=True)

    assert result["dry_run"] is True and result["books"] == 2
    assert tree(lib["tmp"] / "X") == before_books
    assert lib["changes"].read_bytes() == before_db
    assert not lib["plans"].exists()
    assert len(pending(lib["changes"])) == 1


def test_a_book_that_cant_be_pushed_is_reported(lib):
    stage(lib["changes"], lib["index"], operation="remove", tag="Color")
    lib["b"].unlink()

    result = do_push(lib)

    assert result["skipped"] == {"missing on disk": 1} and result["edited"] == 1
    db = tag_changes.connect(lib["changes"], readonly=True)
    results = {Path(r["path"]).name: r["result"] for r in db.execute("SELECT path, result FROM change_books")}
    db.close()
    assert results == {"1.cbz": "edited", "2.cbz": "skipped: missing on disk"}


def test_a_push_that_stops_partway_resumes_its_own_plan(lib, monkeypatch):
    stage(lib["changes"], lib["index"], operation="remove", tag="Color")
    real, calls = tag_edit.rewrite_book, []

    def stop_on_second(path, entry_name, new_comicinfo):
        calls.append(Path(path).name)
        if len(calls) == 2:
            raise KeyboardInterrupt  # the job was stopped
        return real(path, entry_name, new_comicinfo)

    monkeypatch.setattr(tag_edit, "rewrite_book", stop_on_second)
    with pytest.raises(KeyboardInterrupt):
        do_push(lib)
    stage(lib["changes"], lib["index"], operation="add", tag="Later", search_tags=["monochrome"])
    calls.clear()
    monkeypatch.setattr(tag_edit, "rewrite_book", real)
    rewrites = count_rewrites(monkeypatch)

    result = do_push(lib)

    assert result["resumed"] is True and (result["edited"], result["already_done"]) == (1, 1)
    assert rewrites == ["2.cbz"]  # only the book not yet done
    assert len(list(lib["plans"].glob("push-*.json"))) == 1
    assert [c["tag"] for c in pending(lib["changes"])] == ["Later"]  # staged after: next push
    assert do_push(lib)["edited"] == 1
    assert tags_of(lib["d"]) == "Monochrome, Later"


def test_a_book_skipped_then_edited_on_resume_isnt_reported_skipped(lib, monkeypatch):
    stage(lib["changes"], lib["index"], operation="remove", tag="Color")
    real, calls = tag_edit.rewrite_book, []

    def flaky_then_stop(path, entry_name, new_comicinfo):
        calls.append(Path(path).name)
        if len(calls) == 1:
            raise OSError("the file is in use")  # a passing error: this book is skipped
        raise KeyboardInterrupt  # then the job is stopped

    monkeypatch.setattr(tag_edit, "rewrite_book", flaky_then_stop)
    with pytest.raises(KeyboardInterrupt):
        do_push(lib)
    monkeypatch.setattr(tag_edit, "rewrite_book", real)

    result = do_push(lib)

    assert result["resumed"] is True and result["edited"] == 2 and result["skipped"] == {}
    assert tags_of(lib["a"]) == "Bigeyes"
    db = tag_changes.connect(lib["changes"], readonly=True)
    assert {r[0] for r in db.execute("SELECT result FROM change_books")} == {"edited"}
    db.close()


def test_a_push_whose_plan_went_missing_is_flagged_not_replayed(lib, monkeypatch):
    # Codex's case on #336: remove B, then rename A to B. Applied twice, the
    # second remove takes away the B the first push made.
    book = [str(lib["c"])]
    stage(lib["changes"], lib["index"], operation="remove", tag="Big Eyes", paths=book)
    stage(lib["changes"], lib["index"], operation="rename", tag="Bigeyes", new_tag="Big Eyes", paths=book)
    monkeypatch.setattr(tag_changes, "_finish", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        do_push(lib)  # the book is rewritten, then the push stops before it's recorded
    monkeypatch.undo()
    assert tags_of(lib["c"]) == "Big Eyes"
    for plan in lib["plans"].glob("push-*.json"):
        plan.unlink()
    rewrites = count_rewrites(monkeypatch)

    result = do_push(lib)

    assert "is missing" in result["attention"] and rewrites == []
    assert tags_of(lib["c"]) == "Big Eyes"
    assert history(lib["changes"])[0]["summary"]["attention"] == result["attention"]
    assert pending(lib["changes"]) == []
    db = tag_changes.connect(lib["changes"], readonly=True)
    assert {r[0] for r in db.execute("SELECT status FROM changes")} == {"attention"}
    db.close()
    assert do_push(lib)["message"] == "nothing is pending"


def test_a_relative_plans_folder_is_stored_whole_so_a_resume_finds_it(lib, monkeypatch):
    # Connector on #336: a relative plan path, resumed from another folder,
    # looked like a push that touched nothing and was replayed.
    book = [str(lib["c"])]
    stage(lib["changes"], lib["index"], operation="remove", tag="Big Eyes", paths=book)
    stage(lib["changes"], lib["index"], operation="rename", tag="Bigeyes", new_tag="Big Eyes", paths=book)
    real_finish = tag_changes._finish
    monkeypatch.chdir(lib["tmp"])
    monkeypatch.setattr(tag_changes, "_finish", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        push(lib["changes"], lib["index"], "state/plans")  # the book is rewritten, then the push stops
    monkeypatch.setattr(tag_changes, "_finish", real_finish)
    elsewhere = lib["tmp"] / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    result = push(lib["changes"], lib["index"], "state/plans")

    assert result["resumed"] is True and tags_of(lib["c"]) == "Big Eyes"
    assert Path(history(lib["changes"])[0]["plan"]).is_absolute()


def test_a_push_stopped_while_writing_its_plan_goes_back_in_the_queue(lib, monkeypatch):
    stage(lib["changes"], lib["index"], operation="remove", tag="Color")
    monkeypatch.setattr(tag_changes.os, "rename", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        do_push(lib)  # the plan was written but never published
    monkeypatch.undo()
    assert [p.name.endswith(".partial") for p in lib["plans"].iterdir()] == [True]
    assert tags_of(lib["a"]) == "Color, Bigeyes"

    result = do_push(lib)

    assert result["edited"] == 2 and tags_of(lib["a"]) == "Bigeyes"
    assert history(lib["changes"])[1]["summary"]["abandoned"] == "stopped before its plan was written"
    assert not list(lib["plans"].glob("*.partial"))


def test_a_change_staged_during_a_push_waits_for_the_next(lib, monkeypatch):
    stage(lib["changes"], lib["index"], operation="remove", tag="Color")
    real = tag_edit.apply_plan

    def stage_meanwhile(*args, **kwargs):
        stage(lib["changes"], lib["index"], operation="add", tag="Late", search_tags=["color"])
        return real(*args, **kwargs)

    monkeypatch.setattr(tag_edit, "apply_plan", stage_meanwhile)
    do_push(lib)

    assert [c["tag"] for c in pending(lib["changes"])] == ["Late"]
    assert "late" not in tags_of(lib["a"]).lower()


# ------------------------------------------------------------ cancel / undo
def test_cancel_drops_a_pending_change_but_not_one_being_pushed(lib, monkeypatch):
    first = stage(lib["changes"], lib["index"], operation="remove", tag="Color")
    second = stage(lib["changes"], lib["index"], operation="add", tag="Sepia", search_tags=["monochrome"])
    cancel(lib["changes"], second["id"])
    with pytest.raises(Refused, match="isn't pending"):
        cancel(lib["changes"], second["id"])

    monkeypatch.setattr(tag_edit, "apply_plan", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        do_push(lib)
    with pytest.raises(Refused, match="let it finish"):
        cancel(lib["changes"], first["id"])
    assert pending(lib["changes"])[0]["pushing"] is True
    monkeypatch.undo()
    do_push(lib)
    assert tags_of(lib["d"]) == "Monochrome"


def test_undo_restores_every_book_a_push_edited(lib):
    infos = {key: read_info(lib[key]) for key in "abc"}
    stage(lib["changes"], lib["index"], operation="rename", tag="bigeyes", new_tag="Big Eyes")
    stage(lib["changes"], lib["index"], operation="add", tag="Sepia", search_tags=["color"])
    result = do_push(lib)

    counts = undo(lib["changes"], result["push"])

    assert counts["restored"] == 3
    assert all(read_info(lib[key]) == infos[key] for key in "abc")
    db = tag_changes.connect(lib["changes"], readonly=True)
    assert {r[0] for r in db.execute("SELECT status FROM changes")} == {"undone"}
    db.close()
    assert history(lib["changes"])[0]["undone_at"]
    with pytest.raises(Refused, match="no push"):
        undo(lib["changes"], 99)


def test_an_undo_that_leaves_a_book_is_not_marked_undone(lib):
    stage(lib["changes"], lib["index"], operation="rename", tag="bigeyes", new_tag="Big Eyes")
    result = do_push(lib)
    pushed_c = lib["c"].read_bytes()
    make_book(lib["c"], "Retagged by hand")

    counts = undo(lib["changes"], result["push"])

    assert (counts["restored"], counts["skipped"]) == (1, 1) and "weren't restored" in counts["attention"]
    assert tags_of(lib["a"]) == "Color, Bigeyes" and tags_of(lib["c"]) == "Retagged by hand"
    latest = history(lib["changes"])[0]
    assert latest["undone_at"] is None and latest["summary"]["undo"]["skipped"] == 1
    assert latest["summary"]["edited"] == 2  # the push's own summary is kept
    db = tag_changes.connect(lib["changes"], readonly=True)
    assert {r[0] for r in db.execute("SELECT status FROM changes")} == {"pushed"}
    db.close()

    lib["c"].write_bytes(pushed_c)  # put the edited book back, and undo again
    counts = undo(lib["changes"], result["push"])

    assert (counts["restored"], counts["already_restored"], counts["skipped"]) == (1, 1, 0)
    assert tags_of(lib["c"]) == "Bigeyes" and history(lib["changes"])[0]["undone_at"]


# ---------------------------------------------------------------------- CLI
def test_cli_stage_list_push_and_undo(lib, capsys):
    base = ["--changes", str(lib["changes"])]
    with_index = base + ["--index", str(lib["index"])]
    assert tag_changes.main(["stage", *with_index, "--rename", "Bigeyes", "Big Eyes"]) == 0
    assert json.loads(capsys.readouterr().out)["books"] == 2
    assert tag_changes.main(["list", *base]) == 0
    assert json.loads(capsys.readouterr().out)["pending"][0]["books"] == 2
    assert tag_changes.main(["push", *with_index, "--plans-dir", str(lib["plans"]), "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True
    assert tag_changes.main(["push", *with_index, "--plans-dir", str(lib["plans"])]) == 0
    out = capsys.readouterr().out
    assert "edited 2 of 2 books" in out
    push_id = json.loads(out[out.index("{"):])["push"]
    assert tags_of(lib["c"]) == "Big Eyes"
    assert tag_changes.main(["undo", *base, "--push", str(push_id)]) == 0
    assert tags_of(lib["c"]) == "Bigeyes"
    assert tag_changes.main(["cancel", *base, "--id", "99"]) == 2
