"""M4b §2 production verifier and launch registry: one witness per layer (shape, intent, paths, integrity)."""
import json
import os
import sys
from pathlib import Path

import pytest

from comic_automation.web import launch_registry as lr
from comic_automation.web.jobs.launch_spec import reconstruct as runner_reconstruct
from comic_automation.web.jobs.store import JobRefused
from comic_automation.web.launch_registry import LaunchRegistry
from comic_automation.web.tool_schema import SCHEMA_DIR

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows launch semantics")


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "Library"
    (root / "Series").mkdir(parents=True)
    return root


@pytest.fixture
def registry(library):
    return LaunchRegistry({"library": (str(library),)}, sys.executable, operator="tester")


def admitted(registry, params):
    """The command the job store would persist for this admission (store.admit's payload fields)."""
    request = registry.preview({"tool": "maintenance", "params": params}).request
    return {"tool_id": request.tool_id, "kind": request.kind, "readonly": request.readonly,
            "dry_run": request.dry_run, "effects": list(request.effects), "seal": dict(request.seal)}


def refused(call):
    with pytest.raises(JobRefused) as exc:
        call()
    return str(exc.value)


def with_arguments(command, arguments):
    edited = json.loads(json.dumps(command))
    edited["seal"]["arguments"] = arguments
    return edited


# --- happy path ------------------------------------------------------------------------------

def test_an_admitted_dry_run_is_reproduced_exactly_at_launch(registry, library):
    command = admitted(registry, {"root": str(library / "Series")})
    assert command["dry_run"] is True and command["readonly"] is True and command["effects"] == []
    args = command["seal"]["arguments"]
    assert args[:5] == ["-X", "utf8", "-m", "scripts.cbz_workflows", "maintenance"]
    assert "--dry-run" in args
    spec = runner_reconstruct(command, registry.reconstruct)       # includes LaunchSpec.validate
    assert spec.seal_document() == command["seal"]
    assert spec.outcome_mapper(0) == "succeeded" and spec.outcome_mapper(1) == "failed"


def test_a_writing_run_is_classified_from_values_not_from_the_browser(registry, library):
    command = admitted(registry, {"root": str(library / "Series"), "dry_run": False})
    assert (command["dry_run"], command["readonly"], command["effects"]) == (False, False, ["writes_files"])
    runner_reconstruct(command, registry.reconstruct)


# --- shape layer -----------------------------------------------------------------------------

@pytest.mark.parametrize("edit", [
    lambda a: a + ["--uncensored-check"],                  # parser accepts it; the schema never emits it
    lambda a: a + ["--bogus"],                             # parser rejects it
    lambda a: a[:5] + a[6:] + [a[5]],                      # positional root after the options: parses, not canonical
    lambda a: ["-m"] + a[2:],                              # prefix changed
])
def test_arguments_that_are_not_a_canonical_build_fail_the_round_trip(registry, library, edit):
    command = admitted(registry, {"root": str(library / "Series")})
    edited = with_arguments(command, edit(command["seal"]["arguments"]))
    if edited["seal"]["arguments"] == command["seal"]["arguments"]:
        pytest.skip("edit produced the same arguments")
    assert refused(lambda: registry.reconstruct(edited)) == "ARGV_ROUND_TRIP_FAILED"


def test_a_changed_subcommand_is_refused(registry, library):
    command = admitted(registry, {"root": str(library / "Series")})
    args = command["seal"]["arguments"]
    edited = with_arguments(command, args[:4] + ["series"] + args[5:])
    assert refused(lambda: registry.reconstruct(edited)) == "SUBCOMMAND_CHANGED"


# --- intent layer ----------------------------------------------------------------------------

def test_dropping_dry_run_round_trips_but_refuses_as_changed_intent(registry, library):
    command = admitted(registry, {"root": str(library / "Series")})
    edited = with_arguments(command, [a for a in command["seal"]["arguments"] if a != "--dry-run"])
    assert refused(lambda: registry.reconstruct(edited)) == "INTENT_CHANGED"


@pytest.mark.parametrize("field, value", [("readonly", False), ("effects", ["writes_files"]), ("kind", "service")])
def test_admitted_classification_must_match_the_reconstructed_one(registry, library, field, value):
    command = admitted(registry, {"root": str(library / "Series")})
    command[field] = value
    assert refused(lambda: registry.reconstruct(command)) == "INTENT_CHANGED"


# --- path layer ------------------------------------------------------------------------------

def test_a_sealed_path_moved_outside_its_root_is_refused(registry, library, tmp_path):
    command = admitted(registry, {"root": str(library / "Series")})
    outside = tmp_path / "Elsewhere"
    outside.mkdir()
    args = [str(outside) if a == str(library / "Series") else a for a in command["seal"]["arguments"]]
    assert refused(lambda: registry.reconstruct(with_arguments(command, args))) == "PATH_OUTSIDE_ROOTS:library"


def test_admission_applies_the_path_policy(registry, tmp_path):
    assert refused(lambda: registry.preview({"tool": "maintenance", "params": {"root": str(tmp_path)}})) \
        == "PATH_OUTSIDE_ROOTS:library"


# --- integrity layer -------------------------------------------------------------------------

def test_an_edited_seal_field_fails_seal_validation(registry, library):
    command = admitted(registry, {"root": str(library / "Series")})
    command["seal"]["environment"]["PYTHONPATH"] = "C:\\evil"
    assert refused(lambda: runner_reconstruct(command, registry.reconstruct)) == "RECONSTRUCTED_LAUNCH_CHANGED"


def test_a_schema_file_changed_after_admission_is_refused_before_its_metadata_is_used(library, tmp_path):
    schemas = tmp_path / "schemas"
    schemas.mkdir()
    (schemas / "maintenance.json").write_bytes((SCHEMA_DIR / "maintenance.json").read_bytes())
    reg = LaunchRegistry({"library": (str(library),)}, sys.executable, schema_dir=schemas, operator="t")
    command = admitted(reg, {"root": str(library / "Series")})
    (schemas / "maintenance.json").write_bytes((SCHEMA_DIR / "maintenance.json").read_bytes() + b"\n")
    assert refused(lambda: runner_reconstruct(command, reg.reconstruct)) == "LAUNCH_INPUT_CHANGED:registry"


# --- trusted inputs and refusals ---------------------------------------------------------------

def test_unknown_tool_missing_interpreter_and_bad_requests_refuse(registry, library, tmp_path):
    assert refused(lambda: registry.preview({"tool": "gap_checker", "params": {}})) == "UNKNOWN_TOOL"
    assert refused(lambda: registry.preview({"tool": "maintenance", "params": {}, "argv": []})) == "INVALID_REQUEST"
    assert refused(lambda: registry.preview({"tool": "maintenance", "params": {"root": str(library), "x": 1}})) \
        == "INVALID_PARAMETERS"
    missing = LaunchRegistry({"library": (str(library),)}, str(tmp_path / "python.exe"), operator="t")
    assert refused(lambda: missing.preview({"tool": "maintenance", "params": {"root": str(library)}})) \
        == "INTERPRETER_MISSING"


def test_a_valid_schema_without_a_reviewed_launch_path_is_refused(library, tmp_path):
    # The schema registry may hold more tools than M4b supports; only SUPPORTED_TOOLS may launch.
    schemas = tmp_path / "schemas"
    schemas.mkdir()
    raw = json.loads((SCHEMA_DIR / "maintenance.json").read_text(encoding="utf-8"))
    (schemas / "maintenance.json").write_text(json.dumps(raw), encoding="utf-8")
    (schemas / "maintenance2.json").write_text(json.dumps(dict(raw, id="maintenance2")), encoding="utf-8")
    reg = LaunchRegistry({"library": (str(library),)}, sys.executable, schema_dir=schemas, operator="t")
    assert "maintenance2" in reg.tools
    assert refused(lambda: reg.preview({"tool": "maintenance2", "params": {"root": str(library)}})) == "UNKNOWN_TOOL"


def test_the_environment_is_built_from_scratch(library):
    environ = {"SYSTEMROOT": r"C:\Windows", "TEMP": r"C:\Temp", "PYTHONPATH": r"C:\evil",
               "PYTHONHOME": r"C:\evil", "PYTHONSTARTUP": r"C:\evil.py", "CBZ_CAMELIA_ROOT": r"C:\evil",
               "SOMETHING_ELSE": "x"}
    reg = LaunchRegistry({"library": (str(library),)}, sys.executable, environ=environ, operator="t")
    env = admitted(reg, {"root": str(library)})["seal"]["environment"]
    assert set(env) <= set(lr.ENV_COPY) | set(lr.ENV_FIXED) | {"PATH"}
    assert not {"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "CBZ_CAMELIA_ROOT", "SOMETHING_ELSE"} & set(env)


# --- import order: a changed source is refused before any of its code runs --------------------

@pytest.fixture
def fake_tool(tmp_path, monkeypatch, library):
    """A tool whose entry module records its own import, in a temporary package."""
    pkg = tmp_path / "m4bfake"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    marker = tmp_path / "imported.txt"
    factory_marker = tmp_path / "other_factory_called.txt"
    (pkg / "tool.py").write_text(
        "import argparse, pathlib\n"
        f"pathlib.Path({str(marker)!r}).write_text('imported')\n"
        "def build_parser():\n"
        "    p = argparse.ArgumentParser(); s = p.add_subparsers(dest='workflow', required=True)\n"
        "    m = s.add_parser('maintenance'); m.add_argument('root'); m.add_argument('--dry-run', action='store_true')\n"
        "    return p\n"
        "def other_parser():\n"
        f"    pathlib.Path({str(factory_marker)!r}).write_text('called')\n"
        "    return build_parser()\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    schemas = tmp_path / "schemas"
    schemas.mkdir()

    def write_schema(parser):
        raw = {"id": "fake", "label": "Fake", "description": "d", "domain": "workflows",
               "module": "m4bfake.tool", "subcommand": "maintenance", "parser": parser,
               "kind": "task", "effects": "writes_files", "dry_run": {"param": "dry_run", "default": True},
               "stop": {"mode": "none", "read_only_runs": "terminate_job", "gate": "test", "reason": "test"},
               "params": [{"key": "root", "type": "path", "role": "library", "kind": "dir", "must_exist": True,
                           "label": "Root", "emit": {"style": "positional"}},
                          {"key": "dry_run", "type": "bool", "default": True, "label": "Dry run",
                           "emit": {"style": "flag", "flag": "--dry-run"}}]}
        (schemas / "fake.json").write_text(json.dumps(raw))

    monkeypatch.setattr(lr, "SUPPORTED_TOOLS", frozenset({"fake"}))
    return pkg, marker, schemas, write_schema


def test_a_changed_entry_source_is_refused_before_the_parser_is_imported(fake_tool, library):
    pkg, marker, schemas, write_schema = fake_tool
    write_schema("m4bfake.tool:build_parser")
    reg = LaunchRegistry({"library": (str(library),)}, sys.executable, schema_dir=schemas, operator="t")
    request = reg.preview({"tool": "fake", "params": {"root": str(library)}}).request
    assert not marker.exists()                                  # admission never imports the tool
    command = {"tool_id": "fake", "kind": request.kind, "readonly": request.readonly,
               "dry_run": request.dry_run, "effects": list(request.effects), "seal": dict(request.seal)}
    (pkg / "tool.py").write_text((pkg / "tool.py").read_text() + "# changed\n")
    assert refused(lambda: reg.reconstruct(command)) == "LAUNCH_INPUT_CHANGED:source"
    assert not marker.exists()                                  # no code from the changed file ran


def test_a_schema_only_parser_factory_change_runs_nothing_before_refusal(fake_tool, library):
    # Codex #222 review: a fresh registry reading a schema that now names another factory in
    # the same (unchanged) module must refuse before importing the module or calling the factory.
    pkg, marker, schemas, write_schema = fake_tool
    write_schema("m4bfake.tool:build_parser")
    reg = LaunchRegistry({"library": (str(library),)}, sys.executable, schema_dir=schemas, operator="t")
    request = reg.preview({"tool": "fake", "params": {"root": str(library)}}).request
    command = {"tool_id": "fake", "kind": request.kind, "readonly": request.readonly,
               "dry_run": request.dry_run, "effects": list(request.effects), "seal": dict(request.seal)}
    write_schema("m4bfake.tool:other_parser")
    fresh = LaunchRegistry({"library": (str(library),)}, sys.executable, schema_dir=schemas, operator="t")
    assert refused(lambda: fresh.reconstruct(command)) == "LAUNCH_INPUT_CHANGED:registry"
    assert not marker.exists() and not (marker.parent / "other_factory_called.txt").exists()


def test_a_parser_outside_the_entry_module_is_not_sealed(fake_tool, library):
    pkg, marker, schemas, write_schema = fake_tool
    write_schema("m4bfake:build_parser")
    reg = LaunchRegistry({"library": (str(library),)}, sys.executable, schema_dir=schemas, operator="t")
    request = reg.preview({"tool": "fake", "params": {"root": str(library)}}).request
    command = {"tool_id": "fake", "kind": request.kind, "readonly": request.readonly,
               "dry_run": request.dry_run, "effects": list(request.effects), "seal": dict(request.seal)}
    assert refused(lambda: reg.reconstruct(command)) == "PARSER_NOT_SEALED"
