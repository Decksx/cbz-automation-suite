"""Tests for comic_automation.library.tag_edit: plan, apply and undo of one tag edit.

What these would catch:
- the tag arithmetic: adding a tag twice, missing a case-insensitive match,
  a rename leaving two copies, or a no-op edit rewriting a book;
- the XML edit touching anything besides the one element (declaration,
  namespaces, other fields, a byte-order mark), or writing unescaped text;
- planning changing any file, or planning a book that changed since indexing;
- apply running without the expected digest/count, or against an edited plan;
- a rewritten book whose pages differ from the original in any byte or order;
- a book that changed after planning being rewritten anyway;
- a crash before or after the swap losing the original ComicInfo or leaving a
  half-written book in place;
- undo not restoring the original ComicInfo byte for byte, or overwriting a
  book that changed again since the edit;
- the tag index not reflecting the edit afterwards;
- the backup note not appearing when an edit changes over 10% of a library.
"""
from __future__ import annotations

import json
import os
import struct
import zipfile
from pathlib import Path

import pytest

from comic_automation.library import tag_edit, tag_index
from comic_automation.library.tag_bulk import Refused, journal_path
from comic_automation.library.tag_edit import (
    apply_plan, build_plan, edited_value, rewrite_comicinfo, undo_plan,
)
from comic_automation.library.tag_index import search, update_index

COMICINFO = (
    '<?xml version="1.0" encoding="utf-8"?>\r\n'
    '<ComicInfo xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\r\n'
    '  <Title>{title}</Title>\r\n'
    '  <Series>R&amp;D Stories</Series>\r\n'
    '{tags}'
    '  <Genre>Drama</Genre>\r\n'
    '</ComicInfo>\r\n'
)


def comicinfo(title: str, tags: str | None) -> bytes:
    line = "" if tags is None else f"  <Tags>{tags}</Tags>\r\n"
    return COMICINFO.format(title=title, tags=line).encode("utf-8")


def make_book(path: Path, tags: str | None, *, info: bytes | None = None) -> Path:
    """A CBZ with a folder entry, stored and deflated pages, then ComicInfo."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(zipfile.ZipInfo("pages/", date_time=(2020, 1, 2, 3, 4, 6)), b"")
        archive.writestr(zipfile.ZipInfo("pages/001.jpg", date_time=(2020, 1, 2, 3, 4, 6)), os.urandom(3000))
        deflated = zipfile.ZipInfo("pages/002.png", date_time=(2021, 5, 6, 7, 8, 10))
        deflated.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(deflated, b"png" * 2000)
        archive.writestr("ComicInfo.xml", info if info is not None else comicinfo(path.stem, tags))
    return path


def entries(path: Path) -> list[tuple]:
    """Every entry's name, header fields and bytes, except ComicInfo.xml."""
    with zipfile.ZipFile(path) as archive:
        return [(i.filename, i.date_time, i.compress_type, i.file_size, i.CRC, archive.read(i))
                for i in archive.infolist() if i.filename != "ComicInfo.xml"]


def read_info(path: Path) -> bytes:
    with zipfile.ZipFile(path) as archive:
        return archive.read("ComicInfo.xml")


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def library(tmp_path):
    comix = tmp_path / "X" / "Comix"
    books = {
        "a": make_book(comix / "A" / "1.cbz", "Color, Big Eyes"),
        "b": make_book(comix / "A" / "2.cbz", "color"),
        "c": make_book(comix / "B" / "3.cbz", "Color, Bigeyes"),
        "d": make_book(comix / "B" / "4.cbz", "Monochrome"),
    }
    index = tmp_path / "index.sqlite3"
    update_index(index, [comix])
    return {"comix": comix, "index": index, **books}


def plan_file(library, tmp_path, tags, **options) -> tuple[Path, dict]:
    plan = build_plan(library["index"], tags, **options)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    return path, plan


def run(path: Path, plan: dict) -> dict:
    return apply_plan(path, expect_digest=plan["digest"], expect_count=len(plan["entries"]))


# ------------------------------------------------------------ tag arithmetic
def test_edited_value_adds_removes_and_renames_case_insensitively():
    assert edited_value("Color, Big Eyes", "add", "  Full   Color ") == "Color, Big Eyes, Full Color"
    assert edited_value("Color, Big Eyes", "add", "color") is None
    assert edited_value(None, "add", "Color") == "Color"
    assert edited_value("Color; Big  Eyes", "remove", "big eyes") == "Color"
    assert edited_value("Color", "remove", "Sepia") is None
    assert edited_value("Color", "remove", "color") == ""
    assert edited_value("Bigeyes, Color", "rename", "bigeyes", "Big Eyes") == "Big Eyes, Color"
    assert edited_value("Bigeyes, Big Eyes", "rename", "Bigeyes", "Big Eyes") == "Big Eyes"
    assert edited_value("Big Eyes", "rename", "Bigeyes", "Big Eyes") is None
    assert edited_value("big eyes", "rename", "Big Eyes", "Big Eyes") == "Big Eyes"  # spelling fix
    for bad in ("", "a, b", "a; b"):
        with pytest.raises(ValueError):
            edited_value("Color", "add", bad)


# ----------------------------------------------------------------- XML edit
def test_rewrite_changes_only_the_one_element():
    original = b"\xef\xbb\xbf" + comicinfo("One", "Color, Big Eyes")
    edited = rewrite_comicinfo(original, "tags", "Color, R&D")
    assert edited == original.replace(b"<Tags>Color, Big Eyes</Tags>", b"<Tags>Color, R&amp;D</Tags>")

    removed = rewrite_comicinfo(original, "tags", "")
    assert removed == original.replace(b"  <Tags>Color, Big Eyes</Tags>\r\n", b"")

    added = rewrite_comicinfo(comicinfo("One", None), "tags", "Color")
    assert added == comicinfo("One", None).replace(b"</ComicInfo>", b"  <Tags>Color</Tags>\r\n</ComicInfo>")
    assert tag_edit.field_value(added, "tags") == "Color" and tag_edit.field_value(added, "genre") == "Drama"

    assert rewrite_comicinfo(b"<ComicInfo><Tags /></ComicInfo>", "tags", "A") == b"<ComicInfo><Tags>A</Tags></ComicInfo>"


def test_rewrite_refuses_what_it_cant_edit_safely():
    for payload in (
        b"<ComicInfo><Tags>A</Tags><Tags>B</Tags></ComicInfo>",
        b'<?xml version="1.0" encoding="utf-16"?><ComicInfo><Tags>A</Tags></ComicInfo>',
        b'<!DOCTYPE x [<!ENTITY e "y">]><ComicInfo><Tags>&e;</Tags></ComicInfo>',
        b"<ComicInfo><Tags>A</Tags>",
        b"<ComicInfo><Tags><Tag>A</Tag></Tags></ComicInfo>",
    ):
        with pytest.raises((ValueError, tag_edit.ElementTree.ParseError)):
            rewrite_comicinfo(payload, "tags", "B")


def test_rewrite_refuses_an_edit_that_doesnt_read_back(monkeypatch):
    monkeypatch.setattr(tag_edit, "escape", lambda value: value + " extra")
    with pytest.raises(ValueError, match="read back"):
        rewrite_comicinfo(comicinfo("One", "Color"), "tags", "Sepia")


def test_a_nested_tags_element_is_left_alone():
    # A Mangadex downloader's layout, seen in X:\Manga.
    nested = (b'<?xml version="1.0" encoding="UTF-8"?>\n<ComicInfo>\n\t<Series>S</Series>\n'
              b'\t<Extra>\n\t\t<Tags>\n\t\t\t<Tag>Mangadex</Tag>\n\t\t</Tags>\n\t</Extra>\n</ComicInfo>\n')
    assert tag_edit.field_value(nested, "tags") is None
    assert rewrite_comicinfo(nested, "tags", "Color") == nested.replace(
        b"</ComicInfo>", b"\t<Tags>Color</Tags>\n</ComicInfo>")
    with_top = nested.replace(b"\t<Series>", b"\t<Tags>A</Tags>\n\t<Series>")
    with pytest.raises(ValueError, match="more than one"):
        rewrite_comicinfo(with_top, "tags", "B")


def test_a_self_closing_element_isnt_read_through_to_a_later_close_tag():
    payload = b"<ComicInfo><Tags /><Notes>keep</Notes><Web><![CDATA[</Tags>]]></Web></ComicInfo>"
    assert rewrite_comicinfo(payload, "tags", "A") == payload.replace(b"<Tags />", b"<Tags>A</Tags>")


# --------------------------------------------------------------------- plan
def test_plan_reads_only_and_skips_no_ops_and_changed_books(library, tmp_path):
    os.utime(library["c"], ns=(library["c"].stat().st_atime_ns, library["c"].stat().st_mtime_ns + 5_000_000_000))
    before = tree(tmp_path / "X")

    _, plan = plan_file(library, tmp_path, ["color"], operation="add", tag="Big Eyes")

    assert tree(tmp_path / "X") == before
    assert [Path(e["source"]).name for e in plan["entries"]] == ["2.cbz"]
    assert plan["entries"][0]["changes"] == {"tags": {"old": "color", "new": "color, Big Eyes"}}
    assert sorted((Path(s["source"]).name, s["reason"]) for s in plan["skipped"]) == [
        ("1.cbz", "already as asked"), ("3.cbz", "changed since it was indexed")]


def test_remove_and_rename_default_to_books_that_have_the_tag(library, tmp_path):
    plan = build_plan(library["index"], None, operation="rename", tag="bigeyes", new_tag="Big Eyes")
    assert [Path(e["source"]).name for e in plan["entries"]] == ["3.cbz"]
    with pytest.raises(ValueError, match="needs --tag"):
        build_plan(library["index"], None, operation="add", tag="Color")


def test_plan_notes_an_edit_over_a_tenth_of_a_library(library, tmp_path):
    plan = build_plan(library["index"], None, operation="remove", tag="Color")
    assert len(plan["entries"]) == 3
    assert len(plan["backup_notes"]) == 1 and "3 of 4 books" in plan["backup_notes"][0]


def test_plan_book_applies_ops_in_order_across_both_fields(library):
    ops = [{"operation": "rename", "field": "tags", "tag": "big eyes", "new_tag": "Bigeyes"},
           {"operation": "add", "field": "tags", "tag": "Sepia"},
           {"operation": "remove", "field": "genre", "tag": "drama"}]
    entry, reason = tag_edit.plan_book(library["a"], str(library["comix"]), ops)
    assert reason is None
    assert entry["changes"] == {"genre": {"old": "Drama", "new": ""},
                                "tags": {"old": "Color, Big Eyes", "new": "Color, Bigeyes, Sepia"}}

    # An add undone by a later remove leaves the book alone.
    undone = [{"operation": "add", "field": "tags", "tag": "Sepia"},
              {"operation": "remove", "field": "tags", "tag": "sepia"}]
    assert tag_edit.plan_book(library["a"], str(library["comix"]), undone) == (None, "already as asked")


def test_a_plan_from_before_per_field_changes_still_applies(library, tmp_path):
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")
    for entry in plan["entries"]:  # the layout #335 wrote
        change = entry.pop("changes")["tags"]
        entry["old_value"], entry["new_value"] = change["old"], change["new"]
    plan["digest"] = tag_edit.plan_digest(plan)
    path.write_text(json.dumps(plan), encoding="utf-8")

    assert run(path, plan)["edited"] == 3
    assert tag_edit.field_value(read_info(library["a"]), "tags") == "Big Eyes"


# -------------------------------------------------------------------- apply
def test_apply_edits_comicinfo_keeps_pages_and_refreshes_the_index(library, tmp_path):
    pages = {key: entries(library[key]) for key in "abc"}
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")

    summary = run(path, plan)

    assert (summary["edited"], summary["skipped"]) == (3, 0) and summary["index"] == "updated 3 books"
    for key in "abc":
        assert entries(library[key]) == pages[key]
        assert not library[key].with_name(library[key].name + tag_edit.PARTIAL_SUFFIX).exists()
    assert tag_edit.field_value(read_info(library["a"]), "tags") == "Big Eyes"
    assert tag_edit.field_value(read_info(library["b"]), "tags") is None
    assert search(library["index"], ["color"])["total"] == 0
    assert search(library["index"], ["big eyes"])["total"] == 1

    again = run(path, plan)
    assert (again["edited"], again["already_done"]) == (0, 3)


def test_a_copy_whose_pages_differ_is_never_swapped_in(library, tmp_path, monkeypatch):
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")
    originals = {key: library[key].read_bytes() for key in "abc"}
    real_copy = tag_edit.shutil.copyfileobj

    def drop_last_byte(reader, writer, length=0):
        data = reader.read()
        writer.write(data[:-1])

    monkeypatch.setattr(tag_edit.shutil, "copyfileobj", drop_last_byte)
    summary = run(path, plan)
    monkeypatch.setattr(tag_edit.shutil, "copyfileobj", real_copy)

    assert (summary["edited"], summary["skipped"]) == (0, 3)
    for key in "abc":
        assert library[key].read_bytes() == originals[key]
        assert not library[key].with_name(library[key].name + tag_edit.PARTIAL_SUFFIX).exists()


def test_a_copy_with_the_wrong_comicinfo_is_never_swapped_in(library, tmp_path, monkeypatch):
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")
    originals = {key: library[key].read_bytes() for key in "abc"}
    real_writestr = zipfile.ZipFile.writestr

    def garble(self, info, data, *args, **kwargs):
        name = info.filename if isinstance(info, zipfile.ZipInfo) else info
        if name == "ComicInfo.xml":
            data = b"<ComicInfo/>"
        return real_writestr(self, info, data, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, "writestr", garble)
    summary = run(path, plan)
    monkeypatch.setattr(zipfile.ZipFile, "writestr", real_writestr)

    assert (summary["edited"], summary["skipped"]) == (0, 3)
    assert all(library[key].read_bytes() == originals[key] for key in "abc")


def test_an_archive_that_cant_be_copied_is_skipped_and_the_run_goes_on(library, tmp_path, monkeypatch):
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")
    original = library["a"].read_bytes()
    real_copy, calls = tag_edit.shutil.copyfileobj, []

    def unsupported_first(reader, writer, length=0):
        calls.append(1)
        if len(calls) == 1:
            raise NotImplementedError("That compression method is not supported")
        real_copy(reader, writer, length)

    monkeypatch.setattr(tag_edit.shutil, "copyfileobj", unsupported_first)
    summary = run(path, plan)

    assert (summary["edited"], summary["skipped"]) == (2, 1)
    assert library["a"].read_bytes() == original


def test_the_index_refresh_reads_only_the_edited_books(library, tmp_path):
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")
    make_book(library["comix"] / "C" / "5.cbz", "Color")  # arrives after indexing
    run(path, plan)
    assert search(library["index"], ["color"])["total"] == 0


def test_apply_refuses_a_wrong_digest_or_count_or_an_edited_plan(library, tmp_path):
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")
    before = tree(tmp_path / "X")
    good = dict(expect_digest=plan["digest"], expect_count=len(plan["entries"]))
    for bad in ({"expect_digest": "0" * 64}, {"expect_count": 99}):
        with pytest.raises(Refused):
            apply_plan(path, **{**good, **bad})
    edited = json.loads(path.read_text(encoding="utf-8"))
    edited["entries"][0]["changes"]["tags"]["new"] = "Something else"
    path.write_text(json.dumps(edited), encoding="utf-8")
    with pytest.raises(Refused, match="edited"):
        apply_plan(path, **good)
    assert tree(tmp_path / "X") == before and not journal_path(path).exists()


def test_apply_skips_a_book_that_changed_after_planning(library, tmp_path):
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")
    make_book(library["b"], "Color, Sepia")  # retagged by something else
    changed = library["b"].read_bytes()

    summary = run(path, plan)

    assert (summary["edited"], summary["skipped"]) == (2, 1)
    assert library["b"].read_bytes() == changed


def test_a_failed_swap_leaves_the_book_and_a_rerun_finishes(library, tmp_path, monkeypatch):
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")
    originals = {key: library[key].read_bytes() for key in "abc"}
    entries_before_b = entries(library["b"])
    real_replace, calls = os.replace, []

    def fail_second(src, dst):
        calls.append(dst)
        if len(calls) == 2:
            raise OSError("disk full")
        real_replace(src, dst)

    monkeypatch.setattr(tag_edit.os, "replace", fail_second)
    first = run(path, plan)
    monkeypatch.setattr(tag_edit.os, "replace", real_replace)

    assert (first["edited"], first["skipped"]) == (2, 1)
    assert library["b"].read_bytes() == originals["b"]
    assert not library["b"].with_name(library["b"].name + tag_edit.PARTIAL_SUFFIX).exists()
    records = [json.loads(line) for line in journal_path(path).read_text(encoding="utf-8").splitlines()]
    assert sum(r["step"] == "intent" for r in records) == 3  # every original was journalled first

    second = run(path, plan)  # the failed book is retried
    assert (second["edited"], second["already_done"]) == (1, 2)
    assert tag_edit.field_value(read_info(library["b"]), "tags") is None
    assert entries(library["b"]) == entries_before_b


def test_a_crash_after_the_swap_is_recorded_not_redone(library, tmp_path):
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")
    run(path, plan)
    journal = journal_path(path)
    lines = journal.read_text(encoding="utf-8").splitlines()
    last_edit = max(i for i, line in enumerate(lines) if json.loads(line)["step"] == "edited")
    journal.write_text("\n".join(lines[:last_edit]) + "\n", encoding="utf-8")  # lose one 'edited' line
    index = json.loads(lines[last_edit])["index"]
    book = Path(plan["entries"][index]["source"])
    stamp = book.stat().st_mtime_ns

    summary = run(path, plan)

    assert (summary["edited"], summary["already_done"]) == (1, 2)
    assert book.stat().st_mtime_ns == stamp  # recorded, not rewritten


def test_resuming_after_a_stop_in_the_index_refresh_repairs_the_index(library, tmp_path, monkeypatch):
    path, plan = plan_file(library, tmp_path, None, operation="rename", tag="Bigeyes", new_tag="Big Eyes")
    real = tag_edit._refresh_index

    def stopped(*args):
        raise KeyboardInterrupt  # the run ends before the index is updated

    monkeypatch.setattr(tag_edit, "_refresh_index", stopped)
    with pytest.raises(KeyboardInterrupt):
        run(path, plan)
    monkeypatch.setattr(tag_edit, "_refresh_index", real)
    assert search(library["index"], ["big eyes"])["total"] == 1  # 1.cbz only: 3.cbz is stale until the rerun

    again = run(path, plan)

    assert (again["already_done"], again["index"]) == (1, "updated 1 books")
    assert search(library["index"], ["big eyes"])["total"] == 2

    monkeypatch.setattr(tag_edit, "_refresh_index", stopped)
    with pytest.raises(KeyboardInterrupt):
        undo_plan(path)
    monkeypatch.setattr(tag_edit, "_refresh_index", real)
    counts = undo_plan(path)
    assert (counts["already_restored"], counts["index"]) == (1, "updated 1 books")
    assert search(library["index"], ["bigeyes"])["total"] == 1


def test_page_headers_keep_their_extra_fields(tmp_path):
    book = tmp_path / "extras.cbz"
    stamp = struct.pack("<HHBI", 0x5455, 5, 1, 1_600_000_000)  # extended timestamp
    with zipfile.ZipFile(book, "w") as archive:
        page = zipfile.ZipInfo("001.jpg", date_time=(2020, 1, 2, 3, 4, 6))
        page.extra = stamp
        archive.writestr(page, os.urandom(2000))
        # Some writers give every entry a ZIP64 record, large or not.
        zip64 = zipfile.ZipInfo("002.jpg", date_time=(2020, 1, 2, 3, 4, 8))
        zip64.extra = stamp + struct.pack("<HHQQ", 0x0001, 16, 2000, 2000)
        zip64.compress_type = zipfile.ZIP_STORED
        archive.writestr(zip64, os.urandom(2000))
        archive.writestr("ComicInfo.xml", comicinfo("x", "Color"))

    def headers(path):
        with zipfile.ZipFile(path) as archive:
            return [(i.filename, i.date_time, i.external_attr, tag_edit._portable_extra(i.extra), i.CRC)
                    for i in archive.infolist() if i.filename != "ComicInfo.xml"]

    before = headers(book)
    assert all(h[3] == stamp for h in before)
    with zipfile.ZipFile(book) as archive:
        assert struct.pack("<HH", 0x0001, 16) in archive.getinfo("002.jpg").extra

    tag_edit.rewrite_book(book, "ComicInfo.xml", comicinfo("x", "Color, Sepia"))

    assert headers(book) == before
    with zipfile.ZipFile(book) as archive:
        assert archive.testzip() is None
        pages = [i for i in archive.infolist() if i.filename != "ComicInfo.xml"]
    # Python's reader skips local-header extras, so read them directly: the
    # timestamp is there, and no stale ZIP64 record (these pages are small).
    with open(book, "rb") as handle:
        for info in pages:
            handle.seek(info.header_offset)
            *_, name_length, extra_length = struct.unpack("<4s5H3I2H", handle.read(30))
            handle.seek(name_length, 1)
            extra = handle.read(extra_length)
            assert extra == stamp, (info.filename, extra.hex())


# --------------------------------------------------------------------- undo
def test_undo_restores_a_book_swapped_before_its_edited_line(library, tmp_path):
    infos = {key: read_info(library[key]) for key in "abc"}
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")
    run(path, plan)
    journal = journal_path(path)
    lines = journal.read_text(encoding="utf-8").splitlines()
    last_edit = max(i for i, line in enumerate(lines) if json.loads(line)["step"] == "edited")
    journal.write_text("\n".join(lines[:last_edit]) + "\n", encoding="utf-8")  # the crash case

    counts = undo_plan(path)

    assert (counts["restored"], counts["skipped"]) == (3, 0)
    assert all(read_info(library[key]) == infos[key] for key in "abc")


def test_undo_finishes_a_restore_it_stopped_before_recording(library, tmp_path, monkeypatch):
    infos = {key: read_info(library[key]) for key in "abc"}
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")
    run(path, plan)
    real_write = tag_edit.Journal.write

    def stop_at_restored(self, **record):
        if record.get("step") == "restored":
            raise KeyboardInterrupt  # the book is back; its line and the index refresh aren't
        return real_write(self, **record)

    monkeypatch.setattr(tag_edit.Journal, "write", stop_at_restored)
    with pytest.raises(KeyboardInterrupt):
        undo_plan(path)
    monkeypatch.undo()

    counts = undo_plan(path)

    assert (counts["restored"], counts["already_restored"], counts["skipped"]) == (2, 1, 0)
    assert all(read_info(library[key]) == infos[key] for key in "abc")
    assert search(library["index"], ["color"])["total"] == 3  # every row re-read, the first one too


def test_undo_leaves_a_book_apply_never_replaced(library, tmp_path, monkeypatch):
    infos = {key: read_info(library[key]) for key in "abc"}
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")
    real_replace, calls = os.replace, []

    def fail_second(src, dst):
        calls.append(dst)
        if len(calls) == 2:
            raise OSError("disk full")
        real_replace(src, dst)

    monkeypatch.setattr(tag_edit.os, "replace", fail_second)
    run(path, plan)
    monkeypatch.setattr(tag_edit.os, "replace", real_replace)

    counts = undo_plan(path)

    assert (counts["restored"], counts["already_restored"], counts["skipped"]) == (2, 1, 0)
    assert all(read_info(library[key]) == infos[key] for key in "abc")
    # Its undo counted the book apply never replaced as restored, so applying
    # again would leave an edit no later undo puts back. A redo is a new plan.
    with pytest.raises(Refused, match="has been undone"):
        run(path, plan)
    assert all(read_info(library[key]) == infos[key] for key in "abc")


def test_undo_restores_the_original_comicinfo_exactly(library, tmp_path):
    infos = {key: read_info(library[key]) for key in "abc"}
    pages = {key: entries(library[key]) for key in "abc"}
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")
    run(path, plan)

    assert undo_plan(path) | {"index": ""} == {"restored": 3, "already_restored": 0, "skipped": 0, "index": ""}
    for key in "abc":
        assert read_info(library[key]) == infos[key] and entries(library[key]) == pages[key]
    assert search(library["index"], ["color"])["total"] == 3
    assert undo_plan(path)["already_restored"] == 3


def test_undo_skips_a_book_changed_since_the_edit(library, tmp_path):
    path, plan = plan_file(library, tmp_path, None, operation="remove", tag="Color")
    run(path, plan)
    make_book(library["a"], "Sepia")
    retagged = library["a"].read_bytes()

    counts = undo_plan(path)

    assert (counts["restored"], counts["skipped"]) == (2, 1)
    assert library["a"].read_bytes() == retagged


# ---------------------------------------------------------------------- CLI
def test_cli_plan_apply_undo(library, tmp_path, capsys):
    out = tmp_path / "p.json"
    args = ["plan", "--index", str(library["index"]), "--rename", "Bigeyes", "Big Eyes", "--out", str(out)]
    assert tag_edit.main(args) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["books"] == 1
    assert tag_edit.main(args) == 2 and "never overwritten" in capsys.readouterr().err

    assert tag_edit.main(["apply", "--plan", str(out), "--expect-digest", printed["digest"],
                          "--expect-count", "1"]) == 0
    assert json.loads(capsys.readouterr().out)["edited"] == 1
    assert tag_edit.field_value(read_info(library["c"]), "tags") == "Color, Big Eyes"

    assert tag_edit.main(["undo", "--plan", str(out)]) == 0
    assert tag_edit.field_value(read_info(library["c"]), "tags") == "Color, Bigeyes"
    assert tag_edit.main(["apply", "--plan", str(out), "--expect-digest", "0" * 64, "--expect-count", "1"]) == 2
