"""Tests for comic_automation.library.tag_bulk: plan, apply and undo.

What these would catch:
- planning changing any file, or planning books that are gone, changed or
  whose destination is taken;
- apply running without the expected digest/count, or against a plan edited
  after it was made;
- a same-size retag after indexing selecting a book for a tag it no longer has;
- a book that changed after planning being moved anyway;
- a cross-drive copy removing the original without a matching copy in place;
- a crash between the journalled intent and the move leaving a book in two
  places, or a rerun redoing finished work;
- the backup mirror copy being left behind (the nightly backup's 10% guard);
- undo not putting every book (and its mirror copy) back.
"""
from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

import pytest

from comic_automation.library import tag_bulk
from comic_automation.library.tag_bulk import Refused, apply_plan, build_plan, journal_path, undo_plan
from comic_automation.library.tag_index import update_index


def make_book(path: Path, tags: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("001.jpg", os.urandom(64))
        archive.writestr("ComicInfo.xml", f"<ComicInfo><Title>{path.stem}</Title><Tags>{tags}</Tags></ComicInfo>")
    return path


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def library(tmp_path):
    comix, manga, mirror = tmp_path / "X" / "Comix", tmp_path / "X" / "Manga", tmp_path / "F" / "comics-backup"
    for name in ("A/1.cbz", "A/2.cbz", "B/3.cbz"):
        make_book(comix / name, "AI Generated, Color")
    make_book(comix / "C/4.cbz", "Color")
    make_book(manga / "D/5.cbz", "AI Generated")
    for book in (comix / "A/1.cbz", comix / "A/2.cbz", manga / "D/5.cbz"):  # B/3 has no backup copy yet
        copy = mirror / book.parent.parent.name / book.parent.name / book.name
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(book.read_bytes())
    index = tmp_path / "index.sqlite3"
    update_index(index, [comix, manga])
    return {"comix": comix, "manga": manga, "mirror": mirror, "index": index,
            "quarantine": tmp_path / "F" / "_quarantine" / "tag-ai"}


def plan_file(library, tmp_path, **kwargs) -> tuple[Path, dict]:
    options = dict(action="quarantine", destination=library["quarantine"], mirror_root=library["mirror"])
    options.update(kwargs)
    plan = build_plan(library["index"], ["ai generated"], **options)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    return path, plan


def run(path: Path, plan: dict):
    return apply_plan(path, expect_digest=plan["digest"], expect_count=len(plan["entries"]))


@pytest.fixture
def cross_drive(monkeypatch):
    """Everything under tmp_path is one drive; make X:->F: behave like two."""
    monkeypatch.setattr(tag_bulk, "_same_drive", lambda a, b: _drive_of(a) == _drive_of(b))


def _drive_of(path) -> str:
    parts = Path(path).parts
    return next((p for p in parts if p in ("X", "F")), "")


def test_plan_reads_only_and_skips_stale_changed_and_taken(library, tmp_path):
    (library["comix"] / "B/3.cbz").write_bytes(b"changed size")
    (library["manga"] / "D/5.cbz").unlink()
    taken = library["quarantine"] / "Comix" / "A" / "2.cbz"
    taken.parent.mkdir(parents=True)
    taken.write_bytes(b"x")
    before = tree(tmp_path / "X")

    _, plan = plan_file(library, tmp_path)

    assert tree(tmp_path / "X") == before
    assert [Path(e["source"]).name for e in plan["entries"]] == ["1.cbz"]
    reasons = sorted(s["reason"].split(":")[0] for s in plan["skipped"])
    assert reasons == ["changed since it was indexed", "destination already taken", "missing on disk (index is stale)"]
    entry = plan["entries"][0]
    assert entry["target"] == str(library["quarantine"] / "Comix" / "A" / "1.cbz")
    assert entry["mirror_target"] == str(library["quarantine"] / "_backup-mirror" / "Comix" / "A" / "1.cbz")


def test_plan_skips_a_same_size_retag_since_indexing(library, tmp_path):
    book = library["comix"] / "A" / "1.cbz"
    size, mtime = book.stat().st_size, book.stat().st_mtime_ns
    with zipfile.ZipFile(book) as archive:
        page = archive.read("001.jpg")
    with zipfile.ZipFile(book, "w") as archive:  # same-length tag, so the same archive size
        archive.writestr("001.jpg", page)
        archive.writestr("ComicInfo.xml", "<ComicInfo><Title>1</Title><Tags>Tan Coloured, Color</Tags></ComicInfo>")
    os.utime(book, ns=(mtime + 5_000_000_000, mtime + 5_000_000_000))
    assert book.stat().st_size == size

    _, plan = plan_file(library, tmp_path)

    assert str(book) not in [e["source"] for e in plan["entries"]]
    assert {"source": str(book), "reason": "changed since it was indexed"} in plan["skipped"]


def test_apply_refuses_without_matching_digest_or_count(library, tmp_path):
    path, plan = plan_file(library, tmp_path)
    before = tree(tmp_path / "X")
    good = dict(expect_digest=plan["digest"], expect_count=len(plan["entries"]))
    for bad in ({"expect_digest": "0" * 64}, {"expect_count": 99}):
        with pytest.raises(Refused):
            apply_plan(path, **{**good, **bad})
    edited = json.loads(path.read_text(encoding="utf-8"))
    edited["entries"][0]["target"] = str(tmp_path / "elsewhere.cbz")
    path.write_text(json.dumps(edited), encoding="utf-8")
    with pytest.raises(Refused, match="edited"):
        apply_plan(path, **good)
    assert tree(tmp_path / "X") == before and not journal_path(path).exists()


def test_quarantine_moves_books_and_backup_copies_then_undo_restores(library, tmp_path, cross_drive):
    path, plan = plan_file(library, tmp_path)
    assert len(plan["entries"]) == 4
    library_before, mirror_before = tree(tmp_path / "X"), tree(library["mirror"])

    summary = run(path, plan)

    assert (summary.moved, summary.mirror_moved, summary.skipped) == (4, 3, 0)
    assert summary.mirror_missing == 0  # B/3 had no backup copy, so none was planned
    assert sorted(tree(tmp_path / "X")) == ["Comix\\C\\4.cbz"]
    quarantined = tree(library["quarantine"])
    for name in ("A/1.cbz", "A/2.cbz", "B/3.cbz"):
        assert quarantined[str(Path("Comix", name))] == library_before[str(Path("Comix", name))]
    assert quarantined[str(Path("_backup-mirror", "Manga", "D", "5.cbz"))] == mirror_before[str(Path("Manga", "D", "5.cbz"))]
    assert set(summary.emptied_folders) == {str(library["comix"] / "A"), str(library["comix"] / "B"),
                                            str(library["manga"] / "D")}

    again = run(path, plan)
    assert (again.moved, again.already_done) == (0, 4)

    restored = undo_plan(path)
    assert restored == {"restored": 4, "mirror_restored": 3, "skipped": 0}
    assert tree(tmp_path / "X") == library_before and tree(library["mirror"]) == mirror_before


def test_a_book_changed_after_planning_is_not_moved(library, tmp_path, cross_drive):
    path, plan = plan_file(library, tmp_path)
    book = library["comix"] / "A/1.cbz"
    os.utime(book, ns=(book.stat().st_atime_ns, book.stat().st_mtime_ns + 10**9))

    summary = run(path, plan)

    assert summary.skipped == 1 and book.exists()
    assert not (library["quarantine"] / "Comix" / "A" / "1.cbz").exists()


def test_a_copy_that_does_not_match_keeps_the_original(library, tmp_path, cross_drive, monkeypatch):
    path, plan = plan_file(library, tmp_path)
    real = tag_bulk._sha256
    monkeypatch.setattr(tag_bulk, "_sha256", lambda p: "bad" if p.name.endswith(".partial") else real(p))

    with pytest.raises(Refused, match="does not match"):
        run(path, plan)

    first = Path(plan["entries"][0]["source"])
    assert first.exists()
    assert not list(library["quarantine"].rglob("*.cbz*"))


def test_a_crash_after_the_copy_is_finished_on_rerun(library, tmp_path, cross_drive):
    path, plan = plan_file(library, tmp_path)
    entry = plan["entries"][0]
    source, target = Path(entry["source"]), Path(entry["target"])
    # State a crash leaves: intent journalled, copy in place, original not yet removed.
    target.parent.mkdir(parents=True)
    target.write_bytes(source.read_bytes())
    tag_bulk.Journal(journal_path(path)).write(index=0, step="intent", source=str(source), target=str(target))

    summary = run(path, plan)

    assert summary.moved == 4 and not source.exists() and target.exists()
    recovered = [r for r in tag_bulk.Journal(journal_path(path)).records() if r.get("recovered")]
    assert [r["index"] for r in recovered] == [0]


def test_move_renames_into_another_library_with_its_backup_copy(library, tmp_path):
    path, plan = plan_file(library, tmp_path, action="move", destination=library["manga"], root=str(library["comix"]))
    assert len(plan["entries"]) == 3

    summary = run(path, plan)

    assert summary.moved == 3 and summary.mirror_moved == 2
    assert (library["manga"] / "A" / "1.cbz").exists() and not (library["comix"] / "A").joinpath("1.cbz").exists()
    assert (library["mirror"] / "Manga" / "A" / "1.cbz").exists()
    undo_plan(path)
    assert (library["comix"] / "A" / "1.cbz").exists() and (library["mirror"] / "Comix" / "A" / "1.cbz").exists()


def test_cli_plan_never_overwrites_a_plan(library, tmp_path, capsys):
    out = tmp_path / "p.json"
    args = ["plan", "--index", str(library["index"]), "--tag", "ai generated", "--action", "quarantine",
            "--destination", str(library["quarantine"]), "--out", str(out)]
    with pytest.raises(SystemExit):  # the backup mirror must be a stated choice
        tag_bulk.main(args)
    args.append("--no-mirror")
    assert tag_bulk.main(args) == 0
    digest = json.loads(capsys.readouterr().out)["digest"]
    assert digest == json.loads(out.read_text(encoding="utf-8"))["digest"]
    assert tag_bulk.main(args) == 2
