"""Intercept the file moves a watcher settlement makes, for failure tests."""

from __future__ import annotations

from scripts import cbz_watcher as watcher


def patch_moves(monkeypatch, fake) -> None:
    """Send every file move a settlement makes through ``fake(source, target, real_move)``.

    Same-volume landings and quarantines rename onto their reservation
    (``_rename_onto_reservation``); cross-volume ones, and the resolver's
    ``settle_file_conflict``, use ``shutil.move``. *fake* is handed the real
    move of whichever call it intercepted, to fall through to. Patching
    ``shutil.move`` alone no longer reaches a same-volume landing.
    """
    real_rename, real_move = watcher._rename_onto_reservation, watcher.shutil.move
    monkeypatch.setattr(watcher, "_rename_onto_reservation",
                        lambda source, target: fake(source, target, real_rename))
    monkeypatch.setattr(watcher.shutil, "move",
                        lambda source, target, *args, **kwargs: fake(source, target, real_move))
