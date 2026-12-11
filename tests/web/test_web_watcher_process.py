"""Fixture snapshots only: no process enumeration, watcher launch or library IO."""
import ctypes
import json
import os
import subprocess
from types import SimpleNamespace

import pytest

from comic_automation.web import watcher_process as w


def wire(rows=(), complete=True):
    return json.dumps({"complete": complete, "rows": list(rows)}).encode()


def row(pid=12, image="python.exe", command_line="fixture"):
    return {"pid": pid, "image": image, "command_line": command_line}


def classify(argv, image="python.exe"):
    # Native Windows tokenization is witnessed separately; these isolate the
    # interpreter grammar from the shell, keeping every case deterministic.
    return w.parse_snapshot(wire([row(image=image)]), tokenize=lambda command: argv)


@pytest.mark.parametrize("argv", [
    ["python.exe", "-m", "scripts.cbz_watcher"],
    ["python.exe", "-mscripts.cbz_watcher"],
    ["python.exe", "-u", "-B", "-m", "scripts.cbz_watcher"],
    ["python.exe", "-uB", "-OOq", "-m", "scripts.cbz_watcher"],
    ["python.exe", "-W", "ignore", "-X", "utf8", "-m", "scripts.cbz_watcher"],
    ["python.exe", "-Wignore", "-Xutf8", "scripts/cbz_watcher.py"],
    ["python.exe", "--check-hash-based-pycs", "always", "scripts/cbz_watcher.py"],
    ["python.exe", "--", r"C:\Private Checkout\CBZ_WATCHER.PY"],
    ["python.exe", r"\\fixture\share\scripts\cbz_watcher.py", "cbz_watcher_old.py"],
])
def test_definite_forms_use_the_execution_argument(argv):
    assert classify(argv) == w.ScanEvidence("definite", pid=12)


@pytest.mark.parametrize("selector", ["-3", "-3.11", "-3.11-64", "-V:PythonCore/3.11"])
def test_py_version_selection_precedes_python_execution(selector):
    assert classify(["py.exe", selector, "-m", "scripts.cbz_watcher"], "PY.EXE").kind == "definite"


@pytest.mark.parametrize("argv", [
    ["python.exe", "api.py"], ["python.exe", "-u", "api.py"],
    ["python.exe"], ["python.exe", "--"], ["python.exe", "-"],
    ["python.exe", "-c", "import scripts.cbz_watcher"],
    ["python.exe", "-c", "cbz_watcher.py"],
    ["python.exe", "-ccbz_watcher.py"],
    ["python.exe", "not_cbz_watcher.py"],
    ["python.exe", "api.py", "this mentions cbz_watcher.py"],
    ["python.exe", "-h"], ["python.exe", "--version"],
])
def test_other_scripts_code_text_and_interactive_modes_are_not_watchers(argv):
    assert classify(argv) == w.ScanEvidence("clear")


@pytest.mark.parametrize("argv", [
    ["python.exe", "cbz_watcher_old.py"],
    ["python.exe", "-m", "scripts.cbz_watcher.old"],
    ["python.exe", "-mscripts.cbz_watcher.old"],
    ["python.exe", "-mCBZ_WATCHER"],
    ["python.exe", "-m", "SCRIPTS.CBZ_WATCHER"],
    ["python.exe", "api.py", "cbz_watcher.py"],
    ["python.exe", "-c", "pass", "cbz_watcher.py"],
    ["python.exe", "-W", "cbz_watcher.py", "api.py"],
    ["python.exe", "-h", "cbz_watcher.py"],
])
def test_markers_in_other_positions_and_suffixed_forms_are_suspicious(argv):
    assert classify(argv) == w.ScanEvidence("suspicious", reason="scan_ambiguous")


@pytest.mark.parametrize("argv", [
    ["python.exe", "--future-option", "api.py"], ["python.exe", "-m"],
    ["python.exe", "-c"], ["python.exe", "-W"], ["python.exe", "-X"],
    ["python.exe", "--check-hash-based-pycs", "bogus", "api.py"],
    ["python.exe", "-3", "api.py"],
])
def test_unsupported_or_incomplete_interpreter_syntax_is_unknown(argv):
    assert classify(argv) == w.ScanEvidence("unknown", reason="candidate_syntax_unknown")


@pytest.mark.parametrize("image", ["PYTHON.EXE", "pythonw.exe", "py.exe"])
def test_candidate_images_with_unreadable_command_lines_are_unknown(image):
    result = w.parse_snapshot(wire([row(image=image, command_line=None)]))
    assert result == w.ScanEvidence("unknown", reason="candidate_command_line_unavailable")


@pytest.mark.parametrize("image", ["elevated.exe", "python.exe.old", "notpython.exe", "node.exe"])
def test_non_candidate_unreadable_command_lines_are_irrelevant(image):
    def forbidden(command):
        pytest.fail("noncandidate command line must never be tokenized")
    assert w.parse_snapshot(wire([row(image=image, command_line=None)]), tokenize=forbidden) == w.ScanEvidence("clear")


@pytest.mark.parametrize("payload,reason", [
    (b"{}", "snapshot_invalid"), (b"[]", "snapshot_invalid"),
    (b"\xff", "snapshot_invalid"), (b'{"complete":true,"rows":[', "snapshot_invalid"),
    (b'{"complete":true,"rows":[],"rows":[]}', "snapshot_invalid"),
    (b'{"complete":true,"rows":NaN}', "snapshot_invalid"),
    (b'{"complete":true,"rows":[{"pid":12,"image":"other.exe","command_line":NaN}]}', "snapshot_invalid"),
    (b'{"complete":true,"rows":[{"pid":12,"image":"other.exe","command_line":Infinity}]}', "snapshot_invalid"),
    (b'{"complete":true,"rows":[{"pid":12,"image":"other.exe","command_line":-Infinity}]}', "snapshot_invalid"),
    (b'{"complete":true,"rows":null}', "snapshot_invalid"),
    (b'{"complete":1,"rows":[]}', "snapshot_incomplete"),
    (wire(complete=False), "snapshot_incomplete"),
])
def test_only_explicit_complete_well_formed_snapshots_are_usable(payload, reason):
    assert w.parse_snapshot(payload) == w.ScanEvidence("unknown", reason=reason)


@pytest.mark.parametrize("changes", [
    {"pid": True}, {"pid": -1}, {"pid": 2**32}, {"pid": "12"},
    {"image": None}, {"image": ""}, {"image": "private\0python.exe"},
    {"image": r"C:\private\python.exe"}, {"extra": True},
])
def test_malformed_rows_cannot_be_an_empty_success(changes):
    value = row(image="other.exe")
    value.update(changes)
    assert w.parse_snapshot(wire([value])) == w.ScanEvidence("unknown", reason="snapshot_invalid")


def test_duplicate_pid_and_missing_fields_refuse():
    assert w.parse_snapshot(wire([row(image="other.exe"), row(image="other.exe")])).kind == "unknown"
    assert w.parse_snapshot(wire([{"pid": 12, "image": "other.exe"}])).kind == "unknown"


def test_idle_process_pid_zero_is_irrelevant_but_a_candidate_cannot_have_it():
    assert w.parse_snapshot(wire([row(pid=0, image="System Idle Process", command_line=None)])) == w.ScanEvidence("clear")
    assert w.parse_snapshot(wire([row(pid=0)])) == w.ScanEvidence("unknown", reason="snapshot_invalid")


def test_caps_accept_the_boundary_and_refuse_one_more(monkeypatch):
    payload = wire()
    monkeypatch.setattr(w, "MAX_BYTES", len(payload))
    assert w.parse_snapshot(payload) == w.ScanEvidence("clear")
    assert w.parse_snapshot(payload + b" ") == w.ScanEvidence("unknown", reason="snapshot_too_large")
    monkeypatch.setattr(w, "MAX_BYTES", 1024 * 1024)
    rows = [row(pid=index + 1, image="other.exe") for index in range(4096)]
    assert w.parse_snapshot(wire(rows)) == w.ScanEvidence("clear")
    assert w.parse_snapshot(wire(rows + [row(pid=4097)])) == w.ScanEvidence("unknown", reason="scan_row_limit")
    tokenizer = lambda command: ["python.exe", "api.py"]
    assert w.parse_snapshot(wire([row(command_line="x" * 8192)]), tokenize=tokenizer).kind == "clear"
    assert w.parse_snapshot(wire([row(command_line="x" * 8193)]), tokenize=tokenizer) == w.ScanEvidence("unknown", reason="scan_command_line_limit")


def test_incomplete_candidate_beats_an_earlier_definite_match():
    rows = [row(), row(pid=13, command_line=None)]
    result = w.parse_snapshot(wire(rows), tokenize=lambda command: ["python.exe", "cbz_watcher.py"])
    assert result == w.ScanEvidence("unknown", reason="candidate_command_line_unavailable")


def test_multiple_or_mixed_matches_do_not_guess_a_pid():
    definite = lambda command: ["python.exe", "cbz_watcher.py"]
    assert w.parse_snapshot(wire([row(), row(pid=13)]), tokenize=definite) == w.ScanEvidence("suspicious", reason="scan_ambiguous")
    forms = iter([["python.exe", "cbz_watcher.py"], ["python.exe", "cbz_watcher_old.py"]])
    assert w.parse_snapshot(wire([row(), row(pid=13)]), tokenize=lambda command: next(forms)).pid is None


def launcher_pair(parent="py.exe", child="python.exe", ppid=12):
    return [dict(row(command_line="parent", image=parent), ppid=1),
            dict(row(pid=13, command_line="child", image=child), ppid=ppid)]


@pytest.mark.parametrize("child", ["python.exe", "pythonw.exe"])
def test_py_launcher_and_matching_direct_child_are_one_logical_watcher(child):
    forms = {"parent": ["py.exe", "-3", "-m", "scripts.cbz_watcher"],
             "child": [child, "-m", "scripts.cbz_watcher"]}
    result = w.parse_snapshot(wire(launcher_pair(child=child)), tokenize=forms.__getitem__)
    assert result == w.ScanEvidence("definite", pid=13)


@pytest.mark.parametrize("ppid", [None, 0, 99])
def test_missing_or_other_ancestry_does_not_collapse_a_pair(ppid):
    result = w.parse_snapshot(wire(launcher_pair(ppid=ppid)),
                              tokenize=lambda command: ["python.exe", "cbz_watcher.py"])
    assert result == w.ScanEvidence("suspicious", reason="scan_ambiguous")


def test_a_matching_parent_cannot_hide_two_children_or_another_watcher():
    rows = launcher_pair() + [dict(row(pid=14), ppid=12)]
    tokenizer = lambda command: ["python.exe", "cbz_watcher.py"]
    assert w.parse_snapshot(wire(rows), tokenize=tokenizer).kind == "suspicious"
    rows[-1]["ppid"] = 99
    assert w.parse_snapshot(wire(rows), tokenize=tokenizer).kind == "suspicious"


def test_distinct_execution_targets_are_not_collapsed():
    forms = {"parent": ["py.exe", r"C:\first\cbz_watcher.py"],
             "child": ["python.exe", r"C:\other\cbz_watcher.py"]}
    assert w.parse_snapshot(wire(launcher_pair()), tokenize=forms.__getitem__).kind == "suspicious"


def test_distinct_execution_modes_are_not_collapsed():
    forms = {"parent": ["py.exe", "-m", "scripts.cbz_watcher"],
             "child": ["python.exe", "cbz_watcher.py"]}
    assert w.parse_snapshot(wire(launcher_pair()), tokenize=forms.__getitem__).kind == "suspicious"


def test_a_py_child_is_not_the_measured_python_interpreter_pair():
    result = w.parse_snapshot(wire(launcher_pair(child="py.exe")),
                              tokenize=lambda command: ["python.exe", "cbz_watcher.py"])
    assert result.kind == "suspicious"


def test_unmeasured_python_redirector_pair_remains_ambiguous():
    # Venv redirectors have not been measured on this host; do not generalize
    # the measured py.exe rule into adopting arbitrary Python parent/child pairs.
    result = w.parse_snapshot(wire(launcher_pair(parent="python.exe")),
                              tokenize=lambda command: ["python.exe", "cbz_watcher.py"])
    assert result == w.ScanEvidence("suspicious", reason="scan_ambiguous")


@pytest.mark.parametrize("ppid", [True, -1, 2**32, "12", 13])
def test_unprovable_or_self_parent_identity_is_unknown(ppid):
    assert w.parse_snapshot(wire(launcher_pair(ppid=ppid))).kind == "unknown"


def test_cyclic_ancestry_does_not_collapse_a_pair():
    rows = launcher_pair()
    rows[0]["ppid"] = 13
    result = w.parse_snapshot(wire(rows), tokenize=lambda command: ["python.exe", "cbz_watcher.py"])
    assert result.kind == "suspicious"


@pytest.mark.parametrize("command", ["", "  ", "private\0path"])
def test_unavailable_candidate_text_is_not_an_empty_scan(command):
    assert w.parse_snapshot(wire([row(command_line=command)])).kind == "unknown"


@pytest.mark.parametrize("argv", [[], [""], None, [True], ["python.exe", None], ["python.exe", "a\0b"]])
def test_invalid_tokenizer_evidence_is_unknown(argv):
    assert classify(argv) == w.ScanEvidence("unknown", reason="tokenization_failed")


def test_tokenizer_exceptions_and_raw_paths_do_not_escape():
    def denied(command):
        raise OSError("private/secret/path")
    assert w.parse_snapshot(wire([row()]), tokenize=denied) == w.ScanEvidence("unknown", reason="tokenization_failed")
    assert w.parse_snapshot("not bytes").kind == "unknown"


@pytest.mark.skipif(os.name != "nt", reason="Windows command-line quoting witness")
@pytest.mark.parametrize("argv", [
    ["python.exe", "-m", "scripts.cbz_watcher"],
    [r"C:\Python With Spaces\python.exe", r"C:\Private Checkout\cbz_watcher.py"],
    ["python.exe", "api.py", "", 'a"b', "ends\\"],
    ["python.exe", "-c", "cbz_watcher.py"],
])
def test_real_windows_tokenization_preserves_argument_boundaries(argv):
    command = subprocess.list2cmdline(argv)
    assert w._windows_argv(command) == tuple(argv)
    expected = "definite" if argv[1] == "-m" or "cbz_watcher.py" in argv[1] else "clear"
    assert w.parse_snapshot(wire([row(command_line=command)])).kind == expected


@pytest.mark.skipif(os.name != "nt", reason="Windows allocation ownership witness")
@pytest.mark.parametrize("count,free_result", [(2, None), (0, None), (2, 1)])
def test_tokenizer_frees_its_allocation_even_when_evidence_is_invalid(monkeypatch, count, free_result):
    args = (ctypes.c_wchar_p * 2)("python.exe", "api.py")
    calls = []
    def convert(command, pointer):
        pointer._obj.value = count
        return args
    def free(pointer):
        calls.append(pointer.value)
        return free_result
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, **kw: SimpleNamespace(
        **({"CommandLineToArgvW": convert} if name == "shell32" else {"LocalFree": free})))
    result = w.parse_snapshot(wire([row()]))
    assert calls == [ctypes.addressof(args)]
    assert result.kind == ("clear" if count == 2 and free_result is None else "unknown")
