"""Same-volume landings and quarantines are one rename, never a copy.

Every placement first reserves its final name with an exclusive create
(``_reserve``). On Windows, ``shutil.move`` can't rename onto that existing
name, so it silently copied into the reservation instead. A crash mid-copy
left a truncated file under the real name. Cleanup doesn't remove it,
because it isn't empty, and a retry kept it over the complete copy when the
two sizes were within ``REPLACEMENT_MIN_GAIN_BYTES``.

A rename keeps the file's identity (``st_dev`` and ``st_ino``, the NTFS file
ID on Windows) and a copy doesn't, which is how these tests tell them apart.
On POSIX ``os.rename`` already replaced the reservation, so the first two
pass there with or without the fix; on Windows they fail without it.
"""

from __future__ import annotations

import os
import zipfile
from pathlib import Path

import pytest

from scripts import cbz_watcher as watcher


def _make_cbz(path: Path, payload_size: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("page1.jpg", b"\0" * payload_size)
    return path


def _file_id(path: Path) -> tuple[int, int]:
    stat = os.stat(path)
    return stat.st_dev, stat.st_ino


def test_a_same_volume_landing_renames_the_file_onto_its_reservation(tmp_path):
    src = _make_cbz(tmp_path / "incoming" / "Berserk" / "Berserk ch. 1.cbz", 5000)
    before, identity = src.read_bytes(), _file_id(src)
    dest = tmp_path / "library" / "Berserk" / "Berserk ch. 1.cbz"
    dest.parent.mkdir(parents=True)

    assert watcher._land(src, dest) is True

    assert _file_id(dest) == identity  # the same file, not a copy of it
    assert dest.read_bytes() == before
    assert not src.exists()


def test_a_same_volume_quarantine_renames_the_loser(tmp_path):
    library = tmp_path / "library" / "Berserk"
    existing = _make_cbz(library / "Berserk ch. 1.cbz", 100)
    incoming = _make_cbz(tmp_path / "incoming" / "Berserk" / "Berserk ch. 1.cbz",
                         100 + watcher.REPLACEMENT_MIN_GAIN_BYTES + 5000)
    existing_id, incoming_id = _file_id(existing), _file_id(incoming)

    assert watcher._settle_by_size(incoming, existing, existing.name, "Berserk") is True

    [quarantined] = sorted((tmp_path / "_quarantine").rglob("*.cbz"))
    assert _file_id(quarantined) == existing_id  # the library copy, moved aside whole
    assert _file_id(existing) == incoming_id  # and the arrival renamed into its place


def test_a_failed_rename_removes_only_its_reservation(tmp_path, monkeypatch):
    src = _make_cbz(tmp_path / "incoming" / "Berserk" / "Berserk ch. 1.cbz", 5000)
    dest = tmp_path / "library" / "Berserk" / "Berserk ch. 1.cbz"
    dest.parent.mkdir(parents=True)

    def refuse(source, target):
        raise PermissionError("the arrival is open in another program")

    monkeypatch.setattr(watcher, "_rename_onto_reservation", refuse)
    with pytest.raises(PermissionError):
        watcher._land(src, dest)

    assert src.is_file()
    assert not dest.exists()  # the empty reservation is gone, so a retry can land
