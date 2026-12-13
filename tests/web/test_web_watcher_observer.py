"""Disposable evidence, deadlines and provenance; no operator watcher/root scan."""
from dataclasses import replace
import threading
import time
from types import SimpleNamespace

import pytest

from comic_automation.web import watcher_observer as w
from comic_automation.web.watcher_mutex import MutexEvidence, WatchRootRefused
from comic_automation.web.watcher_process import ScanEvidence

ROOT = SimpleNamespace(mutex_name='Global\\CBZWatcher-1-2')


def composition(mutex='absent', scan='clear', *, root_reader=None, recheck=None):
    return w.observe(100, threading.Event(), source='trusted-source',
        root_reader=root_reader or (lambda source: ROOT),
        mutex_probe=lambda root: MutexEvidence(mutex, 'mutex_access_denied' if mutex == 'unknown' else None),
        scanner=lambda *a: ScanEvidence(scan, 42 if scan == 'definite' else None,
                                       'scan_failed' if scan == 'unknown' else None),
        recheck=recheck or (lambda root: None))


@pytest.mark.parametrize('mutex,scan,state,owner,pid,ok', [
    ('absent','clear','stopped','none',None,True),
    ('present','clear','unverified','unverified',None,True),
    ('absent','suspicious','unverified','unverified',None,True),
    ('present','suspicious','unverified','unverified',None,True),
    ('absent','definite','running','external',42,True),
    ('present','definite','running','external',42,True),
    ('unknown','clear','unknown','unverified',None,True),
    ('unknown','definite','unknown','unverified',None,True),
    ('absent','unknown','unknown','unverified',None,False),
    ('present','unknown','unknown','unverified',None,False),
])
def test_projection_precedence_never_adopts_a_pid(mutex, scan, state, owner, pid, ok):
    dto = composition(mutex, scan)
    assert (dto['state'], dto['owner'], dto['pid'], dto['scan_ok']) == (state, owner, pid, ok)
    assert dto['job_id'] is None and dto['display_command'] is None
    assert set(dto) == set(w.unknown()) and len(dto) == 12


@pytest.mark.parametrize('stage', ['root', 'recheck'])
def test_root_failure_or_drift_cannot_publish_stopped(stage):
    def refuse(*args):
        raise WatchRootRefused('root_identity_changed')
    dto = composition(**{('root_reader' if stage == 'root' else 'recheck'): refuse})
    assert dto['state'] == 'unknown' and dto['reason'] == 'root_identity_changed'


def test_unexpected_error_does_not_expose_paths():
    def fail(*args):
        raise OSError('C:/private/credential')
    dto = composition(root_reader=fail)
    assert dto['reason'] == 'observation_failed' and 'private' not in str(dto)


def test_cache_keeps_original_time_provenance_age_and_five_second_limit():
    now = [10.0]
    calls = []
    def operation(*args, **kwargs):
        calls.append(1)
        return composition()
    stamps = iter(['UTC-original', 'UTC-next', 'UTC-extra'])
    observer = w.WatcherObserver(operation=operation, clock=lambda: now[0], utcnow=lambda: next(stamps))
    try:
        first = observer.get()
        assert first['state'] == 'stopped' and first['cached'] is False
        now[0] = 14.999
        cached = observer.get()
        assert cached['cached'] and cached['observed_at'] == 'UTC-original'
        assert 4998 <= cached['age_ms'] <= 4999 and len(calls) == 1
        cached['observed_via'].clear()
        assert observer.get()['observed_via'] == ['watch_root', 'mutex', 'cim']
        now[0] = 15
        assert observer.get()['cached'] is False and len(calls) == 2
    finally:
        assert observer.close()


def test_blocked_root_is_inside_single_worker_and_late_result_is_discarded():
    entered, release = threading.Event(), threading.Event()
    calls, threads = [], []
    def root_reader(source):
        calls.append(source)
        threads.append(threading.current_thread().name)
        entered.set()
        release.wait()
        return ROOT
    def operation(deadline, cancelled, source):
        return w.observe(deadline, cancelled, source=source, root_reader=root_reader,
            mutex_probe=lambda root: MutexEvidence('absent'),
            scanner=lambda *args: ScanEvidence('clear'), recheck=lambda root: None)
    observer = w.WatcherObserver(operation=operation, source='fixture', budget=.05)
    try:
        started = time.monotonic()
        assert observer.get()['reason'] == 'observation_timeout'
        assert time.monotonic() - started < 1
        assert entered.is_set()
        for _ in range(20):
            assert observer.get()['reason'] == 'observation_in_progress'
        assert calls == ['fixture'] and threads == ['watcher-observation']
        assert observer.close(0) is False
        release.set()
        observer.wait_closed()
        assert observer._cache is None
        assert observer.get()['state'] == 'unknown'
    finally:
        release.set()
        observer.wait_closed()


def test_expired_operation_cannot_publish_even_if_it_finishes_without_waiting():
    now = [0.0]
    def late(*args, **kwargs):
        now[0] = 6
        return composition()
    observer = w.WatcherObserver(clock=lambda: now[0], operation=late)
    try:
        assert observer.get()['state'] == 'unknown' and observer._cache is None
    finally:
        observer.close()


def test_real_read_watch_root_stat_is_bounded_without_starting_cim(tmp_path, monkeypatch):
    from comic_automation.web import watcher_mutex, watcher_collect
    root = tmp_path / 'intake'; root.mkdir()
    source = tmp_path / 'fixture.py'
    source.write_text(f'WATCH_FOLDER = {str(root)!r}\n')
    entered, release = threading.Event(), threading.Event()
    threads, launches = [], []
    real_identity = watcher_mutex._directory_identity
    def blocked_identity(path):
        threads.append(threading.current_thread().name)
        entered.set(); release.wait()
        return real_identity(path)
    monkeypatch.setattr(watcher_mutex, '_directory_identity', blocked_identity)
    monkeypatch.setattr(watcher_collect, '_launch', lambda: launches.append(1))
    observer = w.WatcherObserver(source=source, budget=.03)
    try:
        assert observer.get()['reason'] == 'observation_timeout' and entered.is_set()
        assert observer.get()['reason'] == 'observation_in_progress'
        assert observer.close(0) is False
    finally:
        release.set(); observer.wait_closed()
    assert threads and set(threads) == {'watcher-observation'}
    assert launches == [] and observer._cache is None


def test_cancelled_shutdown_cannot_publish_or_start_another_observation():
    entered, release = threading.Event(), threading.Event()
    def operation(*args, **kwargs):
        entered.set(); release.wait(); return composition()
    observer = w.WatcherObserver(operation=operation, budget=.03)
    try:
        assert observer.get()['state'] == 'unknown' and entered.is_set()
        assert observer.close(0) is False
        assert observer.get() == w.unknown()
    finally:
        release.set(); observer.wait_closed()
    assert observer._cache is None


def test_early_worker_failure_is_not_misreported_as_a_deadline():
    def failure(*args,**kwargs): raise OSError('private/path')
    observer=w.WatcherObserver(operation=failure)
    try:
        dto=observer.get()
        assert dto['state']=='unknown' and dto['reason']=='observation_failed'
        assert 'private' not in str(dto)
    finally:
        assert observer.close()
