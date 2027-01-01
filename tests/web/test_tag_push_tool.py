"""The console's "Push Staged Tag Changes" tool runs the real push.

A real console job needs a detached runner, which can't start from inside a
Job Object (see test_m4c_acceptance.py). This runs the exact command and
environment the console seals for the tool instead, so it catches:
- the schema's options drifting from tag_changes' parser;
- the fixed paths pointing anywhere but the console's own index, staged
  changes and plans folder;
- the Dry run box not reaching the command, or a dry run writing anything.
"""
from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

from comic_automation.library import tag_changes
from comic_automation.library.tag_index import update_index
from comic_automation.web.config import load_console_config
from comic_automation.web.launch_registry import SUPPORTED_TOOLS, LaunchRegistry

from web_support import write_config


def _book(path: Path, tags: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("001.jpg", b"page")
        archive.writestr("ComicInfo.xml", f"<ComicInfo><Title>{path.stem}</Title><Tags>{tags}</Tags></ComicInfo>")


def _tags(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        text = archive.read("ComicInfo.xml").decode("utf-8")
    return text.split("<Tags>", 1)[1].split("</Tags>", 1)[0]


def _run(request):
    seal = request.seal
    return subprocess.run([seal["executable"], *seal["arguments"]], cwd=seal["cwd"], env=seal["environment"],
                          capture_output=True, text=True, timeout=120)


def test_the_push_tool_pushes_what_the_card_staged(tmp_path):
    assert "tag_push" in SUPPORTED_TOOLS
    comix = tmp_path / "Comix"
    for name in ("a", "b"):
        _book(comix / f"{name}.cbz", "Color, bigeyes")
    state = tmp_path / "state"
    state.mkdir()
    config = load_console_config(write_config(state, f"[paths]\nlibrary = ['{comix}']\n"), environ={})
    library = state / "library"
    update_index(library / "tag_index.sqlite3", [comix])
    tag_changes.stage(library / "tag_changes.sqlite3", library / "tag_index.sqlite3",
                      operation="rename", tag="bigeyes", new_tag="Big Eyes")
    registry = LaunchRegistry({}, sys.executable, operator="t", fixed=config.fixed_values)

    dry = registry.preview({"tool": "tag_push", "params": {}}).request  # the Dry run box starts ticked
    assert dry.dry_run and dry.seal["arguments"][-1] == "--dry-run"
    done = _run(dry)
    assert done.returncode == 0, done.stderr
    assert _tags(comix / "a.cbz") == "Color, bigeyes" and not (library / "plans").exists()

    real = registry.preview({"tool": "tag_push", "params": {"dry_run": False}}).request
    assert "--dry-run" not in real.seal["arguments"]
    done = _run(real)
    assert done.returncode == 0, done.stderr
    assert [_tags(comix / f"{name}.cbz") for name in ("a", "b")] == ["Color, Big Eyes"] * 2
    assert tag_changes.pending(library / "tag_changes.sqlite3") == []
    assert [push["summary"]["edited"] for push in tag_changes.history(library / "tag_changes.sqlite3")] == [2]
    assert len(list((library / "plans").glob("push-*.json"))) == 1
