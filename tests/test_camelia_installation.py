"""Both GUI entry points resolve the satellite without depending on the cwd."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import camelia_decensor, cbz_watcher


@pytest.mark.parametrize("module", ["cbz_watcher", "camelia_decensor"])
@pytest.mark.parametrize("override", ["default", "environment", "argument"])
def test_camelia_checkout_default_and_overrides_from_another_cwd(tmp_path, module, override):
    # Import in a fresh process: the environment defaults are captured at import.
    repo = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.pop("CBZ_CAMELIA_ROOT", None)
    env["PYTHONPATH"] = str(repo)
    configured = tmp_path / "custom checkout"
    if override != "default":
        env["CBZ_CAMELIA_ROOT"] = str(configured)
    argv = [] if module == "cbz_watcher" else ["unused.cbz"]
    if override == "argument":
        configured = tmp_path / "explicit checkout"
        argv += ["--camelia-root", str(configured)]
    code = (
        f"from scripts import {module} as m; "
        "import json; "
        + ("p=m.build_argument_parser(); " if module == "cbz_watcher" else "p=m.build_parser(); ")
        + f"print(json.dumps(str(p.parse_args({argv!r}).camelia_root)))"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env,
                            capture_output=True, text=True, check=True)
    expected = repo / "_related" / "autodecen" if override == "default" else configured
    assert Path(json.loads(result.stdout)) == expected


def test_watcher_missing_camelia_cli_explains_root_override(tmp_path, monkeypatch):
    python = tmp_path / "python.exe"
    python.touch()
    root = tmp_path / "missing checkout"
    monkeypatch.setattr(cbz_watcher, "CAMELIA_PYTHON", python)
    monkeypatch.setattr(cbz_watcher, "CAMELIA_ROOT", root)
    with pytest.raises(cbz_watcher.AiDecensorError) as error:
        cbz_watcher.run_ai_decensor(tmp_path / "Book.cbz", tmp_path / "Comix")
    message = str(error.value)
    assert str(root / "scripts" / "process_cbz.py") in message
    assert "CBZ_CAMELIA_ROOT" in message
    assert "--camelia-root" in message


def test_batch_missing_camelia_inspector_explains_root_override(tmp_path):
    with pytest.raises(FileNotFoundError) as error:
        camelia_decensor.load_camelia_inspector(tmp_path)
    message = str(error.value)
    assert str(tmp_path / "library_backlog.py") in message
    assert "CBZ_CAMELIA_ROOT" in message
    assert "--camelia-root" in message
