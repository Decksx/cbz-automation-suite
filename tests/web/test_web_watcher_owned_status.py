"""Status uses real temporary ownership composition and the retained worker."""
from functools import partial
import threading
import pytest
from comic_automation.web import watcher_observer as w
from comic_automation.web.watcher_mutex import MutexEvidence
from comic_automation.web.watcher_process import ScanEvidence
from test_web_watcher_ownership import owned, bound, ledger  # noqa: F401


def operation(owned, *, scan=None, mutex='present', recheck=None):
    reader, root, real_scan, *_ = owned
    return partial(w.observe, root_reader=lambda source: root,
        scanner=lambda *a: scan or real_scan, mutex_probe=lambda root: MutexEvidence(mutex),
        recheck=recheck or reader.root_recheck)


def observe(owned, **kw):
    return operation(owned, **kw)(5, threading.Event(), ownership=owned[0])


def test_verified_owner_projects_only_existing_dto_fields(owned):
    dto = observe(owned)
    assert set(dto) == set(w.unknown()) and len(dto) == 12
    assert (dto['state'], dto['owner'], dto['pid'], dto['job_id']) == (
        'running', 'console', 12, '01MAFJ8NP2540YWYZA123R5ETD')
    assert dto['display_command'] is None and dto['reason'] is None


@pytest.mark.parametrize('kind,pid,state,owner', [
    ('definite', 999, 'running', 'external'),
    ('clear', None, 'unverified', 'unverified'),
    ('suspicious', None, 'unverified', 'unverified'),
    ('unknown', None, 'unknown', 'unverified')])
def test_scan_conflicts_never_attribute_the_console(owned, kind, pid, state, owner):
    dto = observe(owned, scan=ScanEvidence(kind, pid))
    assert (dto['state'], dto['owner'], dto['job_id']) == (state, owner, None)


@pytest.mark.parametrize('kind,mutex', [('clear', 'absent'), ('suspicious', 'present')])
def test_holding_candidate_with_nondefinite_scan_stays_unverified(owned, kind, mutex):
    # Keep the real holding row. Clear process/mutex evidence cannot erase it.
    dto = observe(owned, scan=ScanEvidence(kind), mutex=mutex)
    assert (dto['state'], dto['owner'], dto['pid'], dto['job_id']) == (
        'unverified', 'unverified', None, None)
    assert dto['reason'] == 'console_owner_unverified'


@pytest.mark.parametrize('scan,mutex,state,owner', [
    (ScanEvidence('clear'), 'absent', 'stopped', 'none'),
    (ScanEvidence('definite', 12), 'present', 'running', 'external')])
def test_no_holding_candidate_preserves_native_verdict(owned, scan, mutex, state, owner):
    owned[4]("UPDATE jobs SET state='succeeded'")
    dto = observe(owned, scan=scan, mutex=mutex)
    assert (dto['state'], dto['owner'], dto['job_id']) == (state, owner, None)


@pytest.mark.parametrize('failure', ['claim', 'command'])
def test_bad_command_or_released_claim_is_unverified_without_leaking_data(owned, monkeypatch, failure):
    from comic_automation.web import watcher_claim
    if failure == 'claim': monkeypatch.setattr(watcher_claim, '_locked_byte', lambda stream: False)
    else: owned[4]('UPDATE jobs SET command_digest=?', ('d'*64,))
    dto = observe(owned)
    assert dto['state'] == 'unverified' and dto['owner'] == 'unverified'
    assert dto['job_id'] is None and dto['reason'] == 'console_owner_unverified'


def test_unknown_mutex_never_calls_ownership(owned, monkeypatch):
    monkeypatch.setattr(owned[0], 'read', lambda *a: pytest.fail('unknown mutex reached ownership'))
    assert observe(owned, mutex='unknown')['state'] == 'unknown'


def test_final_observer_root_check_cannot_publish_console_owner(owned):
    def refuse(root): raise w.WatchRootRefused('root_identity_changed')
    dto = observe(owned, recheck=refuse)
    assert dto['state'] == 'unknown' and dto['job_id'] is None


def test_real_worker_ownership_is_cached_with_original_timestamp(owned):
    reader = owned[0]
    observer = w.WatcherObserver(ownership=reader, operation=operation(owned),
        clock=reader.commands.candidates.clock, utcnow=lambda: '2026-12-23T23:40:00Z')
    try:
        first = observer.get(); calls = list(owned[3]); second = observer.get()
        assert first['owner'] == second['owner'] == 'console'
        assert first['observed_at'] == second['observed_at'] and second['cached']
        assert owned[3] == calls
    finally: observer.wait_closed()


def test_blocked_ownership_retains_the_single_worker_and_discards_late_result(owned, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    reader = owned[0]; original = reader.read; threads = []
    def blocked(*args):
        threads.append(threading.current_thread().name); entered.set(); release.wait()
        return original(*args)
    monkeypatch.setattr(reader, 'read', blocked)
    observer = w.WatcherObserver(ownership=reader, operation=operation(owned), budget=.05)
    try:
        assert observer.get()['state'] == 'unknown' and entered.is_set()
        assert observer.get()['reason'] == 'observation_in_progress'
        assert not observer.close(0)
    finally:
        release.set(); observer.wait_closed()
    assert threads == ['watcher-observation'] and observer._cache is None


def test_factory_binds_the_same_pinned_home_and_source(owned):
    candidates = owned[0].commands.candidates; source = owned[0].commands.source
    observer = w.build_observer(candidates.home, candidates.identity, source=source)
    try:
        reader = observer.ownership
        assert reader.commands.candidates is reader.claims.candidates
        assert reader.commands.candidates.home == candidates.home
        assert reader.commands.candidates.identity == candidates.identity
        assert reader.commands.source == observer.source == source
    finally: observer.wait_closed()


def test_authenticated_route_returns_console_ownership_from_real_worker(owned, tmp_path):
    from web_support import make_app, login, call
    app = make_app(tmp_path)
    reader = owned[0]
    app.watcher = w.WatcherObserver(ownership=reader, operation=operation(owned),
        clock=reader.commands.candidates.clock)
    app.jobs = object()  # status must not use an admission/recovery service
    try:
        auth, _ = login(app)
        response = call(app, 'GET', '/api/watcher', headers=auth)
        assert response.status == 200
        assert response.json['owner'] == 'console' and response.json['job_id'] == '01MAFJ8NP2540YWYZA123R5ETD'
        assert response.headers['cache-control'] == 'no-store'
        assert str(tmp_path) not in str(response.json)
    finally: app.watcher.wait_closed()
