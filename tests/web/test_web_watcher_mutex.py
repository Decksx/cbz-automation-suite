"""Temporary-root M6a native evidence: no live watcher or library scan."""
from dataclasses import replace
import os
from pathlib import Path
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest

from comic_automation.web import watcher_mutex as w
from comic_automation.library.watcher_instance import watcher_instance_lock

REPO = Path(__file__).resolve().parents[2]


def source_for(tmp_path, root):
    source = tmp_path / "fixture_watcher.py"
    source.write_text(f"WATCH_FOLDER = {str(root)!r}\n", encoding="utf-8")
    return source


@pytest.fixture
def root(tmp_path):
    intake = tmp_path / "intake"
    intake.mkdir()
    return w.read_watch_root(source_for(tmp_path, intake))


class API:
    """Spy has no ownership API; a caller trying one fails the test."""
    def __init__(self, handle=123, error=0, close=True):
        self.handle, self.error, self.close_result = handle, error, close
        self.calls = []

    def open(self, access, inherit, name):
        self.calls.append(("open", access, inherit, name))
        if isinstance(self.handle, Exception):
            raise self.handle
        return self.handle, self.error

    def close(self, handle):
        self.calls.append(("close", handle))
        if isinstance(self.close_result, Exception):
            raise self.close_result
        return self.close_result


def test_source_is_read_without_import_and_root_is_not_created(tmp_path):
    intake = tmp_path / "intake"
    intake.mkdir()
    marker = tmp_path / "imported"
    source = source_for(tmp_path, intake)
    with source.open("a", encoding="utf-8") as stream:
        stream.write(f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")
    binding = w.read_watch_root(source)
    assert binding.supplied == intake and binding.resolved == intake.resolve()
    assert binding.identity == (intake.stat().st_dev, intake.stat().st_ino)
    assert not marker.exists()
    absent = tmp_path / "absent"
    source_for(tmp_path, absent)
    with pytest.raises(w.WatchRootRefused):
        w.read_watch_root(source)
    assert not absent.exists()


@pytest.mark.parametrize("text", ["", "WATCH_FOLDER = 1", "WATCH_FOLDER = 'relative'",
                                  "WATCH_FOLDER = '\\x00'", "WATCH_FOLDER = str('x')", "["])
def test_unknown_source_refuses_without_raw_path(tmp_path, text):
    source = tmp_path / "private_source.py"
    source.write_text(text, encoding="utf-8")
    with pytest.raises(w.WatchRootRefused) as caught:
        w.read_watch_root(source)
    assert str(caught.value) == "watch_source_unknown"
    assert str(tmp_path) not in str(caught.value)


def test_missing_source_and_non_directory_refuse(tmp_path):
    with pytest.raises(w.WatchRootRefused):
        w.read_watch_root(tmp_path / "missing.py")
    ordinary = tmp_path / "ordinary"
    ordinary.write_text("data")
    with pytest.raises(w.WatchRootRefused, match="root_identity_invalid"):
        w.read_watch_root(source_for(tmp_path, ordinary))


@pytest.mark.parametrize("identity", [(0, 1), (1, 0), (-1, 1), (True, 1), (1, False),
                                      (1, 2**128), (1,), [1, 2], ("1", 2)])
def test_unprovable_identity_never_names_a_mutex(identity):
    with pytest.raises(w.WatchRootRefused, match="root_identity_invalid"):
        w.mutex_name(identity)


@pytest.mark.skipif(os.name != "nt", reason="Windows M1 key witness")
def test_physical_key_matches_m1_and_recheck_reads_new_source_bytes(tmp_path):
    first, other = tmp_path / "a", tmp_path / "b"
    first.mkdir(); other.mkdir()
    source = source_for(tmp_path, first)
    before = w.read_watch_root(source)
    with watcher_instance_lock(first) as owner:
        assert before.mutex_name == owner.mutex_name
    original = source.stat()
    source_for(tmp_path, other)
    os.utime(source, ns=(original.st_atime_ns, original.st_mtime_ns))
    assert source.stat().st_size == original.st_size
    assert w.read_watch_root(source).identity != before.identity
    with pytest.raises(w.WatchRootRefused, match="root_identity_changed"):
        w.recheck_watch_root(before)


def test_source_and_identity_drift_are_not_published(root, monkeypatch):
    changed = replace(root, resolved=root.resolved / "other")
    monkeypatch.setattr(w, "read_watch_root", lambda source: changed)
    with pytest.raises(w.WatchRootRefused, match="root_identity_changed"):
        w.recheck_watch_root(root)


def test_supplied_resolved_identity_disagreement_refuses(root, monkeypatch):
    values = iter([root.identity, (root.identity[0], root.identity[1] + 1)])
    monkeypatch.setattr(w, "_directory_identity", lambda path: next(values))
    with pytest.raises(w.WatchRootRefused, match="root_identity_changed"):
        w.read_watch_root(root.source)


def test_denied_stat_has_only_a_fixed_reason(root, monkeypatch):
    def denied(path):
        raise PermissionError("private/secret/path")
    monkeypatch.setattr(w, "_directory_identity", denied)
    with pytest.raises(w.WatchRootRefused) as caught:
        w.read_watch_root(root.source)
    assert str(caught.value) == "root_identity_unknown"


@pytest.mark.parametrize("mode,device,inode", [(stat.S_IFREG, 1, 1), (stat.S_IFDIR, 0, 1),
                                              (stat.S_IFDIR, 1, 0), (stat.S_IFDIR, True, 1)])
def test_stat_evidence_must_be_a_directory_with_positive_integer_identity(mode, device, inode):
    path = SimpleNamespace(stat=lambda: SimpleNamespace(st_mode=mode, st_dev=device, st_ino=inode))
    with pytest.raises(w.WatchRootRefused, match="root_identity_invalid"):
        w._directory_identity(path)


@pytest.mark.parametrize("handle,error,status,reason", [
    (None, 2, "absent", None), (0, 2, "absent", None),
    (None, 5, "unknown", "mutex_access_denied"),
    (None, 0, "unknown", "mutex_open_failed"),
    (None, 6, "unknown", "mutex_open_failed"),
    (None, 123, "unknown", "mutex_open_failed"),
    (None, True, "unknown", "mutex_open_failed"),
    (True, 0, "unknown", "mutex_open_failed"),
    (-1, 0, "unknown", "mutex_open_failed"),
    (123, 0, "present", None), (123, 5, "unknown", "mutex_open_failed"),
])
def test_only_not_found_is_absence_and_all_opened_handles_close(root, handle, error, status, reason):
    api = API(handle, error)
    result = w.probe_mutex(root, api=api)
    assert (result.status, result.reason) == (status, reason)
    expected = [("open", w.SYNCHRONIZE, False, root.mutex_name)]
    if type(handle) is int and handle > 0:
        expected.append(("close", handle))
    assert api.calls == expected


@pytest.mark.parametrize("outcome", [False, 1, OSError("private close path")])
def test_close_uncertainty_overrides_presence(root, outcome):
    api = API(close=outcome)
    result = w.probe_mutex(root, api=api)
    assert result == w.MutexEvidence("unknown", "mutex_close_failed")
    assert api.calls[-1] == ("close", 123)


def test_open_and_adapter_exceptions_are_unknown(root, monkeypatch):
    assert w.probe_mutex(root, api=API(OSError("private open path"))).status == "unknown"
    def unavailable():
        raise RuntimeError("private adapter path")
    monkeypatch.setattr(w, "_MutexAPI", unavailable)
    assert w.probe_mutex(root) == w.MutexEvidence("unknown", "mutex_api_unavailable")


@pytest.mark.parametrize("changes", [{"mutex_name":"Global\\foreign"}, {"identity":(0, 1)}])
def test_forged_binding_never_queries_another_object(root, changes):
    api = API()
    assert w.probe_mutex(replace(root, **changes), api=api).status == "unknown"
    assert api.calls == []


@pytest.mark.skipif(os.name != "nt", reason="Windows non-owning kernel witness")
def test_unowned_object_presence_does_not_block_a_contained_contender(root):
    # A retained non-owning handle preserves existence after M1 releases it.
    api = w._MutexAPI()
    retained = None
    try:
        with watcher_instance_lock(root.supplied):
            retained, error = api.open(w.SYNCHRONIZE, False, root.mutex_name)
            assert retained and error == 0
        assert w.probe_mutex(root).status == "present"
        child = subprocess.run([sys.executable, "-c",
            "import sys;from comic_automation.library.watcher_instance import watcher_instance_lock;"
            "\nwith watcher_instance_lock(sys.argv[1]): print('acquired')", str(root.supplied)],
            cwd=REPO, capture_output=True, text=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW)
        assert child.returncode == 0 and child.stdout.strip() == "acquired", child.stderr
    finally:
        if retained:
            assert api.close(retained)
    assert w.probe_mutex(root).status == "absent"
