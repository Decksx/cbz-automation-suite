"""Temporary names beside a library book stay valid for very long names.

A cross-volume landing copies to ``.<name>.cbz-landing`` first. With a
245-character book name that is 259 characters, over NTFS's 255-character
limit for one name, so the move failed with WinError 123 on every pass
(2026-12-29, "A Necromancer Betrayed by His Comrades ..."). The AI
rollback copy (``.<name>.ai-rollback.tmp``) had the same problem.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from scripts import cbz_watcher as watcher

SERIES = ("A Necromancer Betrayed by His Comrades and Executed Revives 10,000 Heroes Who Had "
          "Become Undead, Builds the Most Powerful Kingdom, and Begins His Quest for Revenge. "
          "Heroic Spirits Gather at the Throne of Darkness")
LONG_NAME = f"{SERIES} Ch. 3 Négociation commercial.cbz"   # 245 characters


def _make_cbz(path: Path, payload_size: int = 100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("page1.jpg", b"\0" * payload_size)
    return path


def _payload(path: Path) -> int:
    with zipfile.ZipFile(path) as zf:
        return len(zf.read("page1.jpg"))


def test_the_regression_name_really_overflows_without_shortening():
    assert len(LONG_NAME) > 240
    assert len(f".{LONG_NAME}{watcher.LANDING_SUFFIX}") > 255


def test_short_names_keep_the_readable_form():
    dest = Path("lib") / "Berserk Ch. 1.cbz"
    assert watcher._landing_path(dest).name == ".Berserk Ch. 1.cbz.cbz-landing"
    assert watcher._hidden_sibling(dest, ".ai-rollback.tmp").name == ".Berserk Ch. 1.cbz.ai-rollback.tmp"


def test_long_names_are_shortened_stably_and_distinctly():
    dest = Path("lib") / LONG_NAME
    other = Path("lib") / LONG_NAME.replace("Ch. 3", "Ch. 4")
    landing = watcher._landing_path(dest)
    assert len(landing.name) <= 255
    assert landing.name.startswith(".") and landing.name.endswith(watcher.LANDING_SUFFIX)
    assert landing == watcher._landing_path(dest)
    assert landing != watcher._landing_path(other)
    assert landing.parent == dest.parent


def test_the_limit_counts_utf16_units_not_characters():
    # 240 astral-plane characters are 480 UTF-16 units: too long for NTFS.
    dest = Path("lib") / ("\U0001F600" * 240 + ".cbz")
    assert len(watcher._landing_path(dest).name) <= 255


@pytest.fixture
def cross_volume(monkeypatch):
    monkeypatch.setattr(watcher, "_same_volume", lambda *a: False)


def test_a_long_name_lands_across_volumes(tmp_path, cross_volume):
    src = _make_cbz(tmp_path / "claim" / LONG_NAME, 321)
    dest = tmp_path / "library" / SERIES / LONG_NAME
    dest.parent.mkdir(parents=True)

    assert watcher._land(src, dest) is True

    assert _payload(dest) == 321
    assert not src.exists()
    assert [p.name for p in dest.parent.iterdir()] == [LONG_NAME]


def test_a_crashed_long_landing_is_cleared(tmp_path):
    series_dir = tmp_path / "library" / SERIES
    reservation = series_dir / LONG_NAME
    series_dir.mkdir(parents=True)
    reservation.touch()
    partial = watcher._landing_path(reservation)
    partial.write_bytes(b"half a copy")
    kept = _make_cbz(series_dir / f"{SERIES} Ch. 1.cbz", 111)

    watcher._clear_stale_landings(tmp_path / "library")

    assert not reservation.exists()
    assert not partial.exists()
    assert _payload(kept) == 111


def test_an_orphaned_hashed_partial_is_cleared(tmp_path):
    series_dir = tmp_path / "library" / SERIES
    series_dir.mkdir(parents=True)
    partial = watcher._landing_path(series_dir / LONG_NAME)
    partial.write_bytes(b"half a copy")

    watcher._clear_stale_landings(tmp_path / "library")

    assert list(series_dir.iterdir()) == []


def test_cleanup_leaves_a_landing_in_progress_alone(tmp_path):
    series_dir = tmp_path / "library" / SERIES
    reservation = series_dir / LONG_NAME
    series_dir.mkdir(parents=True)
    reservation.touch()
    partial = watcher._landing_path(reservation)
    partial.write_bytes(b"copying")

    with watcher._destination_lock(reservation) as owned:
        assert owned
        watcher._clear_stale_landings(tmp_path / "library")

    assert reservation.exists() and partial.exists()


def test_a_legacy_partial_is_still_cleared(tmp_path):
    series_dir = tmp_path / "library" / "Berserk"
    reservation = series_dir / "Berserk Ch. 1.cbz"
    series_dir.mkdir(parents=True)
    reservation.touch()
    partial = series_dir / ".Berserk Ch. 1.cbz.cbz-landing"
    partial.write_bytes(b"half a copy")

    watcher._clear_stale_landings(tmp_path / "library")

    assert list(series_dir.iterdir()) == []


def test_ai_rollback_restores_a_long_name(tmp_path):
    archive = _make_cbz(tmp_path / "library" / SERIES / LONG_NAME, 999)
    backup = _make_cbz(tmp_path / "backups" / LONG_NAME, 123)

    watcher.restore_ai_decensor_backups([(archive, backup)])

    assert _payload(archive) == 123
    assert [p.name for p in archive.parent.iterdir()] == [LONG_NAME]


CBR_LONG = LONG_NAME[:-4] + ".cbr"


@pytest.mark.parametrize("name", [CBR_LONG, "Berserk Ch. 1.cbr", "cover.jpg"])
def test_a_non_cbz_landing_in_progress_is_left_alone(tmp_path, name):
    """.cbr and ancillary files land through the same path (Codex, PR #304)."""
    series_dir = tmp_path / "library" / "Series"
    reservation = series_dir / name
    series_dir.mkdir(parents=True)
    reservation.touch()
    partial = watcher._landing_path(reservation)
    partial.write_bytes(b"copying")

    with watcher._destination_lock(reservation) as owned:
        assert owned
        watcher._clear_stale_landings(tmp_path / "library")

    assert reservation.exists() and partial.exists()


@pytest.mark.parametrize("name", [CBR_LONG, "Berserk Ch. 1.cbr"])
def test_a_crashed_non_cbz_landing_is_cleared(tmp_path, name):
    series_dir = tmp_path / "library" / "Series"
    reservation = series_dir / name
    series_dir.mkdir(parents=True)
    reservation.touch()
    watcher._landing_path(reservation).write_bytes(b"half a copy")

    watcher._clear_stale_landings(tmp_path / "library")

    assert list(series_dir.iterdir()) == []


def test_an_empty_non_cbz_file_without_a_partial_is_kept(tmp_path):
    series_dir = tmp_path / "library" / "Series"
    series_dir.mkdir(parents=True)
    (series_dir / "notes.txt").touch()

    watcher._clear_stale_landings(tmp_path / "library")

    assert [p.name for p in series_dir.iterdir()] == ["notes.txt"]
