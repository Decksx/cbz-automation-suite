"""Bounded composition with temporary sealed files, never a real watcher."""
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import os
from pathlib import Path
import threading

import pytest

from comic_automation.web import watcher_registry as wr
from comic_automation.web import watcher_observer as wo
from comic_automation.web.jobs.launch_spec import FileSeal, LaunchSpec
from comic_automation.web.jobs.store import JobRefused
from comic_automation.web.launch_registry import ParamRefused, exit_code_outcome
from comic_automation.web.watcher_mutex import read_watch_root, recheck_watch_root

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows physical root identity")


@pytest.fixture
def fixture(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    root = tmp_path / "intake"
    root.mkdir()
    source = repo / "scripts" / "cbz_watcher.py"
    source.write_text(f"WATCH_FOLDER = {str(root)!r}\nraise AssertionError('never import')\n")
    exe, schema = repo / "fixture.exe", repo / "watcher.json"
    exe.write_bytes(b"not an executable")
    schema.write_bytes(b"{}")
    def build():
        assert threading.current_thread().name == "watcher-observation"
        files = tuple(FileSeal(role, path, hashlib.sha256(path.read_bytes()).hexdigest())
                      for role, path in (("source", source), ("interpreter", exe), ("registry", schema)))
        return LaunchSpec(exe, ("-X", "utf8", "-m", "scripts.cbz_watcher"), repo,
                          {"FIXTURE": "1"}, files, "exit-code-v1", exit_code_outcome)
    return source, root, build, exe, schema


@contextmanager
def observer(fixture, **kwargs):
    source = fixture[0]
    def read(path):
        assert path == source   # reject default/foreign source before I/O
        return read_watch_root(path)
    obs = wo.WatcherObserver(source=source, root_reader=kwargs.pop("root_reader", read),
                             operation=kwargs.pop("operation", lambda *a, **k: pytest.fail("native scan")),
                             **kwargs)
    try:
        yield obs
    finally:
        obs.wait_closed()


def test_all_template_and_root_work_is_bounded_and_root_recheck_is_last(fixture, monkeypatch):
    source, root, build, _, _ = fixture
    order = []
    original_hash, original_validate = wr._sha256, LaunchSpec.validate
    def hash_source(path):
        assert threading.current_thread().name == "watcher-observation"
        assert path == source
        order.append("source_hash")
        return original_hash(path)
    def validate(spec, command):
        assert threading.current_thread().name == "watcher-observation"
        result = original_validate(spec, command)
        order.append("files")
        return result
    monkeypatch.setattr(wr, "_sha256", hash_source)
    monkeypatch.setattr(LaunchSpec, "validate", validate)
    def read(path):
        assert path == source
        order.append("root")
        return read_watch_root(path)
    def template():
        order.append("template")
        return build()
    def recheck(value):
        assert threading.current_thread().name == "watcher-observation"
        order.append("recheck")
        recheck_watch_root(value)
    with observer(fixture, root_reader=read, root_recheck=recheck) as obs:
        value = wr.prepare_watcher_spec(obs, template)
        assert type(value) is wr.PreparedWatcherSpec
        assert value.watch_folder == str(root.resolve())
        assert value.spec.seal_document()["version"] == 2
        assert value.spec.watcher_start.root_identity == read_watch_root(source).identity
        assert value.spec.outcome_id == "watcher-exit-v1"
        assert obs._cache is None
    assert order == ["source_hash", "root", "template", "files", "recheck"]


def test_a_foreign_root_source_cannot_be_substituted(fixture):
    source = fixture[0]
    root = read_watch_root(source)
    # Recheck the unchanged physical fixture: only initial source attribution
    # should distinguish this foreign-source snapshot, not a missing file later.
    with observer(fixture, root_reader=lambda _: replace(root, source=source.with_name("other.py")),
                  root_recheck=lambda _: recheck_watch_root(root)) as obs:
        with pytest.raises(JobRefused, match="^INVALID_WATCHER_PREVIEW_INPUT$"):
            wr.prepare_watcher_spec(obs, fixture[2])


def test_source_edit_during_root_read_refuses_even_with_preserved_metadata(fixture):
    source, _, build, _, _ = fixture
    def read(path):
        assert path == source
        root = read_watch_root(path)
        stat = source.stat()
        before = source.read_bytes()
        source.write_bytes(before.replace(b"never import", b"NEVER IMPORT"))
        os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        assert source.stat().st_size == stat.st_size
        return root
    with observer(fixture, root_reader=read) as obs:
        with pytest.raises(JobRefused, match="^LAUNCH_INPUT_CHANGED:source$"):
            wr.prepare_watcher_spec(obs, build)


@pytest.mark.parametrize("role,index", [("source", 0), ("interpreter", 3), ("registry", 4)])
def test_changed_sealed_file_is_rehashed_before_root_recheck(fixture, role, index):
    target = fixture[index]
    reached = []
    def changed():
        spec = fixture[2]()
        stat = target.stat()
        data = target.read_bytes()
        target.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        return spec
    with observer(fixture, root_recheck=lambda _: reached.append("root")) as obs:
        with pytest.raises(JobRefused, match="^LAUNCH_INPUT_CHANGED:" + role + "$"):
            wr.prepare_watcher_spec(obs, changed)
    assert not reached


def test_root_replacement_during_template_work_cannot_return_a_sealed_candidate(fixture):
    _, root, build, _, _ = fixture
    def changed():
        spec = build()
        root.rename(root.with_name("old_intake"))
        root.mkdir()
        return spec
    with observer(fixture) as obs:
        with pytest.raises(wo.FreshObservationRefused, match="watcher_preview_failed"):
            wr.prepare_watcher_spec(obs, changed)


@pytest.mark.parametrize("stage", ["source_hash", "builder", "file_rehash", "root_recheck"])
def test_blocked_registry_io_retains_common_slot_and_discards_late_result(fixture, monkeypatch, stage):
    entered, release = threading.Event(), threading.Event()
    clock = [0.0]
    builds = []
    original_hash, original_validate = wr._sha256, LaunchSpec.validate
    def block():
        entered.set()
        assert release.wait(5)
    def hash_source(path):
        if stage == "source_hash": block()
        return original_hash(path)
    def build():
        builds.append(1)
        if stage == "builder": block()
        return fixture[2]()
    def validate(spec, command):
        if stage == "file_rehash": block()
        return original_validate(spec, command)
    def recheck(root):
        if stage == "root_recheck": block()
        return recheck_watch_root(root)
    monkeypatch.setattr(wr, "_sha256", hash_source)
    monkeypatch.setattr(LaunchSpec, "validate", validate)
    original_start = threading.Thread.start
    def start(thread):
        original_start(thread)
        if thread.name == "watcher-observation":
            assert entered.wait(2)
            clock[0] = 1.0
    monkeypatch.setattr(threading.Thread, "start", start)
    with observer(fixture, budget=.05, clock=lambda: clock[0], root_recheck=recheck) as obs:
        try:
            with pytest.raises(wo.FreshObservationRefused, match="^observation_timeout$"):
                wr.prepare_watcher_spec(obs, build)
            for _ in range(3):
                with pytest.raises(wo.FreshObservationRefused, match="^observation_in_progress$"):
                    wr.prepare_watcher_spec(obs, build)
                with pytest.raises(wo.FreshObservationRefused, match="^observation_in_progress$"):
                    obs.bind_root()
            binding = read_watch_root(fixture[0])
            with pytest.raises(wo.FreshObservationRefused, match="^observation_in_progress$"):
                obs.fresh_absence(wo.WatcherStartBinding(binding.identity, binding.mutex_name))
            assert obs.get()["reason"] == "observation_in_progress"
            assert len(builds) == (0 if stage == "source_hash" else 1)
            assert obs.close(0) is False
        finally:
            release.set()
        obs.wait_closed()
        assert obs._cache is None


def test_preparation_neither_uses_nor_replaces_completed_display_cache(fixture):
    with observer(fixture, operation=lambda *a, **k: wo.unknown()) as obs:
        before = obs.get()
        first = wr.prepare_watcher_spec(obs, fixture[2])
        second = wr.prepare_watcher_spec(obs, fixture[2])
        assert first.spec.seal_document() == second.spec.seal_document()
        after = obs.get()
        assert after["cached"] is True and after["observed_at"] == before["observed_at"]
        assert set(after) == set(before) and "watch_folder" not in after


def test_parameter_refusals_survive_but_unclassified_exception_text_does_not(fixture):
    def refused():
        raise ParamRefused("PATH_MISSING", "resolver_comix_root")
    def broken():
        raise OSError("private path must not escape")
    with observer(fixture) as obs:
        with pytest.raises(ParamRefused) as exc:
            wr.prepare_watcher_spec(obs, refused)
        assert exc.value.key == "resolver_comix_root"
        with pytest.raises(wo.FreshObservationRefused, match="^watcher_preview_failed$"):
            wr.prepare_watcher_spec(obs, broken)


@pytest.mark.parametrize("now", [5.0, 6.0, -1.0])
def test_completed_candidate_is_rejected_if_caller_clock_expired_or_went_back(fixture, now):
    calls = [0]
    def clock():
        if threading.current_thread().name == "watcher-observation": return 0.0
        calls[0] += 1
        return now if calls[0] >= 3 else 0.0
    with observer(fixture, clock=clock) as obs:
        with pytest.raises(wo.FreshObservationRefused, match="^observation_timeout$"):
            wr.prepare_watcher_spec(obs, fixture[2])


def test_closed_observer_refuses_before_any_builder_work(fixture):
    with observer(fixture) as obs:
        assert obs.close()
        with pytest.raises(wo.FreshObservationRefused, match="^observation_unavailable$"):
            wr.prepare_watcher_spec(obs, lambda: pytest.fail("build after close"))


def test_foreign_observer_cannot_supply_a_registry_operation():
    class ForeignObserver:
        def _prepare_registry(self, operation):
            pytest.fail("foreign observer was accepted")
    with pytest.raises(TypeError, match="Trusted observer and template builder required"):
        wr.prepare_watcher_spec(ForeignObserver(), lambda: None)


def test_noncallable_builder_is_rejected_before_the_slot_is_entered(fixture, monkeypatch):
    with observer(fixture) as obs:
        monkeypatch.setattr(obs, "_prepare_registry", lambda _: pytest.fail("entered slot"))
        with pytest.raises(TypeError, match="Trusted observer and template builder required"):
            wr.prepare_watcher_spec(obs, None)


def test_close_after_worker_publication_but_before_caller_relock_refuses(fixture, monkeypatch):
    """The worker's cancellation guard has already passed. Close in the
    caller's pre-wait clock hook, after proving a candidate was published, so
    only the caller-side cancellation guard can reject this result."""
    published, calls = [], [0]
    def clock():
        if threading.current_thread().name == "watcher-observation":
            return 0.0
        calls[0] += 1
        if calls[0] == 2:
            obs._thread.join(2)
            assert not obs._thread.is_alive()
            assert len(published) == 1 and type(published[0]) is wr.PreparedWatcherSpec
            assert obs.close(0) is True
        return 0.0
    with observer(fixture, clock=clock) as obs:
        original = obs._run_prepared
        def recorded(deadline, completed, holder, operation):
            original(deadline, completed, holder, operation)
            assert len(holder) == 1 and holder[0][1] is None
            published.append(holder[0][0])
        monkeypatch.setattr(obs, "_run_prepared", recorded)
        with pytest.raises(wo.FreshObservationRefused, match="^observation_unavailable$"):
            wr.prepare_watcher_spec(obs, fixture[2])
        assert obs._cache is None
