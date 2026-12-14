"""Root-only requests share the actual observer slot and never prove absence.

Real root tests use temporary intake/source fixtures. No machine scan, native
mutex probe, real watcher or production source/root is used.
"""
from contextlib import contextmanager
from dataclasses import FrozenInstanceError, replace
import os
from pathlib import Path
import threading

import pytest

from comic_automation.web import watcher_observer as w
from comic_automation.web.jobs import watcher_gate
from comic_automation.web.jobs.store import JobRefused
from comic_automation.web.watcher_mutex import read_watch_root

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows physical directory identity')


@pytest.fixture
def root(tmp_path):
    intake = tmp_path / 'intake'; intake.mkdir()
    source = tmp_path / 'watcher_fixture.py'
    source.write_text(f'WATCH_FOLDER = {str(intake)!r}\nraise AssertionError("never import this fixture")\n')
    return read_watch_root(source)


@contextmanager
def observer(root, **kwargs):
    value = w.WatcherObserver(source=root.source, **kwargs)
    try:
        yield value
    finally:
        assert value.close()


def test_real_temporary_source_root_and_recheck_return_immutable_preview_inputs(root, monkeypatch):
    monkeypatch.setattr(w, 'probe_mutex', lambda *a, **k: pytest.fail('preview must not probe mutexes'))
    monkeypatch.setattr(w, 'collect_scan', lambda *a, **k: pytest.fail('preview must not scan processes'))
    with observer(root, operation=lambda *a, **k: pytest.fail('root binding must not scan or probe')) as obs:
        result = obs.bind_root()
        assert type(result) is w.PreviewWatchRoot
        assert result.binding.root_identity == root.identity
        assert result.binding.identity_key == root.mutex_name
        assert result.watch_folder == str(root.resolved)
        with pytest.raises(FrozenInstanceError):
            result.watch_folder = 'elsewhere'
        assert obs._cache is None


def test_root_recheck_is_last_and_runs_inside_the_worker(root):
    order = []
    def read(source):
        assert source == root.source
        order.append(('read', threading.current_thread().name))
        return read_watch_root(source)
    def recheck(value):
        order.append(('recheck', threading.current_thread().name))
        w.recheck_watch_root(value)
    with observer(root, root_reader=read, root_recheck=recheck) as obs:
        obs.bind_root()
    assert order == [('read', 'watcher-observation'), ('recheck', 'watcher-observation')]


def test_root_requests_reobserve_and_never_use_or_replace_the_display_cache(root):
    reads = []
    def read(source):
        reads.append(1); return read_watch_root(source)
    with observer(root, root_reader=read, operation=lambda *a, **k: w.unknown()) as obs:
        before = obs.get()
        first, second = obs.bind_root(), obs.bind_root()
        assert first == second and reads == [1, 1]
        after = obs.get()
        assert after['cached'] is True and set(after) == set(before)
        assert after['observed_at'] == before['observed_at']
        assert 'watch_folder' not in after and type(obs._cache) is dict


@pytest.mark.parametrize('stage', ['read', 'recheck'])
def test_stalled_root_io_retains_the_common_slot_and_discards_late_results(root, stage, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls, clock = [], [0.0]
    def block():
        entered.set(); release.wait()
    def read(source):
        calls.append(1)
        if stage == 'read': block()
        return read_watch_root(source)
    def recheck(value):
        if stage == 'recheck': block()
        w.recheck_watch_root(value)
    original = threading.Thread.start
    def started(thread):
        original(thread)
        if thread.name == 'watcher-observation':
            assert entered.wait(2)
            clock[0] = 1.0  # expire only after the selected I/O stage is blocked
    monkeypatch.setattr(threading.Thread, 'start', started)
    obs = w.WatcherObserver(source=root.source, root_reader=read, root_recheck=recheck,
                            budget=.05, clock=lambda: clock[0])
    try:
        with pytest.raises(w.FreshObservationRefused, match='^observation_timeout$'):
            obs.bind_root()
        assert entered.is_set()
        for _ in range(5):
            with pytest.raises(w.FreshObservationRefused, match='^observation_in_progress$'):
                obs.bind_root()
            with pytest.raises(w.FreshObservationRefused, match='^observation_in_progress$'):
                obs.fresh_absence(w.WatcherStartBinding(root.identity, root.mutex_name))
        assert obs.get()['reason'] == 'observation_in_progress' and calls == [1]
        assert obs.close(0) is False
    finally:
        release.set(); obs.wait_closed()
    assert obs._cache is None


def test_display_cache_remains_responsive_during_a_root_binding(root):
    entered, release = threading.Event(), threading.Event()
    results = []
    def read(source):
        entered.set(); release.wait(); return read_watch_root(source)
    with observer(root, root_reader=read, operation=lambda *a, **k: w.unknown()) as obs:
        obs.get()
        caller = threading.Thread(target=lambda: results.append(obs.bind_root()))
        caller.start()
        try:
            assert entered.wait(2)
            assert obs.get()['cached'] is True
            with pytest.raises(w.FreshObservationRefused, match='observation_in_progress'):
                obs.bind_root()
        finally:
            release.set(); caller.join(2)
        assert not caller.is_alive() and results[0].watch_folder == str(root.resolved)


def test_a_live_display_worker_refuses_root_work_without_starting_a_reader(root):
    entered, release = threading.Event(), threading.Event()
    def operation(*a, **k):
        entered.set(); release.wait(); return w.unknown()
    reads, results = [], []
    with observer(root, operation=operation, root_reader=lambda _: reads.append(1)) as obs:
        caller = threading.Thread(target=lambda: results.append(obs.get()))
        caller.start()
        try:
            assert entered.wait(2)
            with pytest.raises(w.FreshObservationRefused, match='observation_in_progress'):
                obs.bind_root()
            assert not reads
        finally:
            release.set(); caller.join(2)
        assert not caller.is_alive()


@pytest.mark.parametrize('change', ['source', 'directory'])
def test_changed_source_or_root_refuses_before_publishing(root, tmp_path, change):
    def read(source):
        value = read_watch_root(source)
        if change == 'source':
            other = tmp_path / 'other'; other.mkdir()
            source.write_text(f'WATCH_FOLDER = {str(other)!r}\n')
        else:
            root.supplied.rename(tmp_path / 'original')
            root.supplied.mkdir()
        return value
    with observer(root, root_reader=read) as obs:
        with pytest.raises(w.FreshObservationRefused, match='^watcher_root_changed$'):
            obs.bind_root()
        assert obs._cache is None


@pytest.mark.parametrize('value', [None, {}, 'C:/private/root'])
def test_untyped_root_inputs_never_publish_and_do_not_leak_paths(root, value):
    with observer(root, root_reader=lambda _: value) as obs:
        with pytest.raises(w.FreshObservationRefused, match='^watcher_root_unavailable$'):
            obs.bind_root()


def test_missing_root_is_never_created(root):
    missing = root.supplied / 'missing'
    root.source.write_text(f'WATCH_FOLDER = {str(missing)!r}\n')
    with observer(root) as obs:
        with pytest.raises(w.FreshObservationRefused, match='watcher_root_unavailable'):
            obs.bind_root()
    assert not missing.exists()


@pytest.mark.parametrize('field', ['source', 'identity', 'key', 'relative', 'nul'])
def test_foreign_source_and_invalid_identity_cannot_be_substituted(root, tmp_path, field):
    other = tmp_path / 'other_source.py'
    other.write_bytes(root.source.read_bytes())
    changes = {'source': {'source': other}, 'identity': {'identity': (0, 1)},
               'key': {'mutex_name': 'wrong'}, 'relative': {'resolved': Path('relative')},
               'nul': {'resolved': Path('C:/bad\0root')}}
    value = replace(root, **changes[field])
    with observer(root, root_reader=lambda _: value) as obs:
        with pytest.raises(w.FreshObservationRefused, match='watcher_root_unavailable'):
            obs.bind_root()


@pytest.mark.parametrize('now', [5.0, 6.0, -1.0])
def test_final_deadline_and_clock_direction_are_rechecked(root, now):
    clock = [0.0]
    def recheck(value):
        w.recheck_watch_root(value); clock[0] = now
    with observer(root, clock=lambda: clock[0], root_recheck=recheck) as obs:
        with pytest.raises(w.FreshObservationRefused, match='^observation_timeout$'):
            obs.bind_root()
        assert obs._cache is None


@pytest.mark.parametrize('now', [5.0, 6.0, -1.0])
def test_expiry_between_worker_publication_and_caller_use_refuses(root, now):
    calls = [0]
    def clock():
        if threading.current_thread().name == 'watcher-observation':
            return 0.0
        calls[0] += 1
        # Start and pre-wait clocks are valid; only the use-site clock changes.
        return now if calls[0] >= 3 else 0.0
    with observer(root, clock=clock) as obs:
        with pytest.raises(w.FreshObservationRefused, match='^observation_timeout$'):
            obs.bind_root()


def test_shutdown_during_binding_cannot_return_a_completed_root(root):
    entered, release = threading.Event(), threading.Event()
    results = []
    def read(source):
        entered.set(); release.wait(); return read_watch_root(source)
    obs = w.WatcherObserver(source=root.source, root_reader=read)
    def bind():
        try:
            results.append(obs.bind_root())
        except w.FreshObservationRefused as error:
            results.append(str(error))
    caller = threading.Thread(target=bind)
    caller.start()
    try:
        assert entered.wait(2) and obs.close(0) is False
    finally:
        release.set(); caller.join(2); obs.wait_closed()
    assert not caller.is_alive() and results == ['observation_unavailable']


def test_a_running_display_does_not_prevent_a_readonly_root_preview(root):
    def running(*a, **k):
        value = w.unknown(); value.update(state='running', owner='external', pid=123)
        return value
    with observer(root, operation=running) as obs:
        assert obs.get()['state'] == 'running'
        assert obs.bind_root().binding.root_identity == root.identity
        assert obs.get()['state'] == 'running' and obs.get()['cached'] is True


def test_closed_observer_refuses_before_reading(root):
    obs = w.WatcherObserver(source=root.source, root_reader=lambda _: pytest.fail('read after close'))
    assert obs.close()
    with pytest.raises(w.FreshObservationRefused, match='observation_unavailable'):
        obs.bind_root()


def test_start_exception_after_root_thread_birth_retains_ownership(root, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    original = threading.Thread.start
    def read(source):
        entered.set(); release.wait(); return read_watch_root(source)
    def started(thread):
        original(thread)
        assert entered.wait(2)
        raise RuntimeError('private/start')
    obs = w.WatcherObserver(source=root.source, root_reader=read)
    monkeypatch.setattr(threading.Thread, 'start', started)
    try:
        with pytest.raises(w.FreshObservationRefused, match='observation_failed'):
            obs.bind_root()
        with pytest.raises(w.FreshObservationRefused, match='observation_in_progress'):
            obs.bind_root()
        assert obs.close(0) is False
    finally:
        release.set(); obs.wait_closed()


def test_preview_root_is_not_native_absence_or_a_reusable_grant(root, monkeypatch):
    with observer(root) as obs:
        result = obs.bind_root()
        monkeypatch.setattr(obs, 'fresh_absence', lambda _: result)
        with pytest.raises(JobRefused, match='^WATCHER_RUNNING:watcher_evidence_invalid$'):
            watcher_gate.fresh_proof(obs, result.binding)
        with pytest.raises(TypeError):
            obs.bind_root(str(root.resolved))
