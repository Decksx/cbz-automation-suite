"""Watcher v2 root binding at the trusted seal boundary; no process is launched.

Temporary files stand in for interpreter/source/schema. Version-1 maintenance
wire shape remains fixed, and a self-consistent but different root must still
fail reconstruction against the admitted seal.
"""
from dataclasses import FrozenInstanceError, replace
import hashlib
import json

import pytest

from comic_automation.web.jobs.launch_spec import FileSeal, LaunchSpec, WatcherStartBinding, reconstruct
from comic_automation.web.jobs.store import JobRefused, _json


@pytest.fixture
def spec(tmp_path):
    files = []
    for role in ("interpreter", "source", "registry"):
        path = tmp_path / role
        path.write_bytes(role.encode())
        files.append(FileSeal(role, path, hashlib.sha256(role.encode()).hexdigest()))
    return LaunchSpec(files[0].path, ("-X", "utf8", "-m", "scripts.cbz_workflows", "maintenance"),
                      tmp_path, {"FIXTURE": "1"}, tuple(files), "exit-code-v1",
                      lambda code: "succeeded" if code == 0 else "failed")


def watcher(spec):
    """A trusted fixture spec, not a production registry or fresh probe."""
    return replace(spec, arguments=("-X", "utf8", "-m", "scripts.cbz_watcher"),
                   outcome_id="watcher-exit-v1",
                   watcher_start=WatcherStartBinding((123, 456), "Global\\CBZWatcher-7b-1c8"))


def command(spec):
    return {"tool_id": "watcher", "kind": "service", "readonly": False,
            "dry_run": False, "effects": ["service"], "seal": spec.seal_document()}


def test_maintenance_v1_wire_shape_is_unchanged(spec):
    """An explicit old wire document catches additions or renaming in v1."""
    files = {file.role: file for file in spec.files}
    expected = {"version": 1, "executable": str(spec.executable),
                "arguments": ["-X", "utf8", "-m", "scripts.cbz_workflows", "maintenance"],
                "cwd": str(spec.cwd), "environment": {"FIXTURE": "1"},
                "stop_policy": "wait", "outcome_id": "exit-code-v1",
                "files": [{"role": role, "path": str(files[role].path), "sha256": files[role].sha256}
                          for role in ("interpreter", "registry", "source")]}
    assert _json(spec.seal_document()) == _json(expected)
    assert reconstruct({"seal": expected}, lambda _: spec) is spec


def test_watcher_v2_round_trips_with_exact_binding(spec):
    bound = watcher(spec)
    admitted = command(bound)
    assert admitted["seal"]["version"] == 2
    assert admitted["seal"]["watcher_start"] == {
        "version": 1, "root_identity": [123, 456], "identity_key": "Global\\CBZWatcher-7b-1c8",
        "policy": "watcher-start-v1"}
    decoded = WatcherStartBinding.from_document(json.loads(_json(admitted["seal"]["watcher_start"])))
    assert decoded == bound.watcher_start
    assert reconstruct(admitted, lambda _: replace(bound, watcher_start=decoded)).seal_document() == admitted["seal"]


def test_binding_does_not_retain_mutable_json_or_return_its_own_storage():
    binding = WatcherStartBinding((123, 456), "Global\\CBZWatcher-7b-1c8")
    supplied = binding.document()
    decoded = WatcherStartBinding.from_document(supplied)
    supplied["root_identity"][0] = 999
    returned = decoded.document()
    returned["root_identity"][1] = 888
    assert decoded.root_identity == (123, 456)
    assert decoded.document() == binding.document()
    with pytest.raises(FrozenInstanceError):
        decoded.identity_key = "changed"


@pytest.mark.parametrize("identity", [(0, 1), (-1, 1), (True, 1), (1, 1.5),
                                      (2**128, 1), (1,), [123, 456], None])
def test_unprovable_or_mutable_root_identity_is_refused(identity):
    # Keep the key self-consistent where formatting is possible, so removing
    # the positivity/range/bool guard cannot survive behind a key mismatch.
    key = "Global\\CBZWatcher-7b-1c8"
    if (isinstance(identity, (tuple, list)) and len(identity) == 2
            and all(isinstance(part, int) for part in identity)):
        key = f"Global\\CBZWatcher-{identity[0]:x}-{identity[1]:x}"
    with pytest.raises(JobRefused, match="^INVALID_WATCHER_START_BINDING$"):
        WatcherStartBinding(identity, key)


@pytest.mark.parametrize("key", [None, "", "Global\\CBZWatcher-7B-1c8", "Global\\CBZWatcher-7b-1c9",
                                  "Local\\CBZWatcher-7b-1c8", "C:/private/root"])
def test_key_must_be_the_exact_m1_physical_key_without_leaking_input(key):
    with pytest.raises(JobRefused) as error:
        WatcherStartBinding((123, 456), key)
    assert str(error.value) == "INVALID_WATCHER_START_BINDING"


@pytest.mark.parametrize("edit", [
    lambda d: {**d, "version": True}, lambda d: {**d, "version": 2},
    lambda d: {**d, "policy": "other"}, lambda d: {**d, "source": "C:/private.py"},
    lambda d: {k: v for k, v in d.items() if k != "identity_key"},
    lambda d: {**d, "root_identity": (123, 456)}, lambda d: [],
])
def test_binding_json_is_an_exact_versioned_shape(edit):
    original = WatcherStartBinding((123, 456), "Global\\CBZWatcher-7b-1c8").document()
    with pytest.raises(JobRefused, match="^INVALID_WATCHER_START_BINDING$"):
        WatcherStartBinding.from_document(edit(original))


def test_reconstructed_root_cannot_replace_the_admitted_one(spec):
    bound = watcher(spec)
    admitted = command(bound)
    changed = replace(bound, watcher_start=WatcherStartBinding((123, 457), "Global\\CBZWatcher-7b-1c9"))
    with pytest.raises(JobRefused, match="^RECONSTRUCTED_LAUNCH_CHANGED$"):
        reconstruct(admitted, lambda _: changed)


@pytest.mark.parametrize("edit", [
    lambda s: {**s, "version": 1},
    lambda s: {k: v for k, v in s.items() if k != "watcher_start"},
    lambda s: {**s, "watcher_start": {**s["watcher_start"], "root_identity": [123, 457],
                                     "identity_key": "Global\\CBZWatcher-7b-1c9"}},
])
def test_changed_or_downgraded_admission_seal_is_refused(spec, edit):
    bound = watcher(spec)
    admitted = command(bound)
    admitted["seal"] = edit(admitted["seal"])
    with pytest.raises(JobRefused, match="^RECONSTRUCTED_LAUNCH_CHANGED$"):
        reconstruct(admitted, lambda _: bound)


@pytest.mark.parametrize("field,value", [("tool_id", "maintenance"), ("kind", "task"),
    ("readonly", True), ("readonly", 0), ("dry_run", True), ("effects", []),
    ("effects", ["service", "writes_files"])])
def test_v2_binding_does_not_authorize_a_different_classification(spec, field, value):
    bound = watcher(spec)
    admitted = command(bound)
    admitted[field] = value
    with pytest.raises(JobRefused, match="^WATCHER_START_CLASSIFICATION_CHANGED$"):
        reconstruct(admitted, lambda _: bound)


@pytest.mark.parametrize("changes", [
    {"watcher_start": None},
    {"arguments": ("-X", "utf8", "-m", "scripts.cbz_workflows")},
    {"arguments": ("-m", "scripts.cbz_watcher")},
    {"outcome_id": "exit-code-v1"},
    {"watcher_start": {"version": 1}},
])
def test_watcher_binding_requires_the_canonical_watcher_spec(spec, changes):
    with pytest.raises(JobRefused):
        replace(watcher(spec), **changes).seal_document()


def test_watcher_outcome_identity_cannot_fall_back_to_a_v1_spec(spec):
    with pytest.raises(JobRefused, match="^WATCHER_START_BINDING_REQUIRED$"):
        replace(spec, outcome_id="watcher-exit-v1").seal_document()


def test_unbound_watcher_module_cannot_use_the_maintenance_mapper(spec):
    with pytest.raises(JobRefused, match="^WATCHER_START_BINDING_REQUIRED$"):
        replace(spec, arguments=("-X", "utf8", "-m", "scripts.cbz_watcher")).seal_document()


def test_v2_still_checks_actual_source_bytes_after_matching_the_seal(spec):
    bound = watcher(spec)
    admitted = command(bound)
    next(file.path for file in bound.files if file.role == "source").write_bytes(b"edited source")
    with pytest.raises(JobRefused, match="^LAUNCH_INPUT_CHANGED:source$"):
        reconstruct(admitted, lambda _: bound)


@pytest.mark.parametrize('identity', [(1, 1), (123, 456), (2**128 - 1, 2**128 - 1)])
def test_binding_key_matches_the_shared_read_only_mutex_projection(identity):
    from comic_automation.web.watcher_mutex import mutex_name
    key = mutex_name(identity)
    assert WatcherStartBinding(identity, key).document()['identity_key'] == key
