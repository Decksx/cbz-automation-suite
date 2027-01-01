"""Real private ledger + bounded observer, with native birth replaced by a recorder.

All sources and roots are temporary. These tests never launch a real watcher;
existing runner tests own the contained native-process lifecycle witnesses.
"""
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time

import pytest

from comic_automation.database import dal
from comic_automation.web import state_dir as sd, watcher_observer as w
from comic_automation.web.jobs import runner as r, watcher_gate as gate, win32
from comic_automation.web.jobs.launch_spec import FileSeal, LaunchSpec, WatcherStartBinding
from comic_automation.web.jobs.store import JobRefused, JobStore, VerifiedRequest
from comic_automation.web.watcher_mutex import read_watch_root
from web_support import private_dir

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows private ledger and runner claim')
BINDING = WatcherStartBinding((11, 22), 'Global\\CBZWatcher-b-16')


def stopped(**changes):
    result = w.unknown()
    result.update(state='stopped', owner='none', scan_ok=True, reason=None,
                  identity_key=BINDING.identity_key, observed_via=['watch_root', 'mutex', 'cim'])
    result.update(changes)
    return result


def settle(owner):
    end = time.monotonic() + 5
    while not owner.done:
        owner.tick()
        assert time.monotonic() < end, (owner.phase, owner.reason)
        time.sleep(.005)


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    state = sd.open_state_dir(private_dir(tmp_path / 'state'), environ={})
    source, schema = tmp_path / 'fixture.py', tmp_path / 'schema.json'
    source.write_text("raise AssertionError('fixture must not execute')")
    schema.write_text('{}')
    exe = Path(sys.executable)
    files = tuple(FileSeal(role, path, hashlib.sha256(path.read_bytes()).hexdigest())
                  for role, path in [('interpreter', exe), ('source', source), ('registry', schema)])
    spec = LaunchSpec(exe, ('-X', 'utf8', '-m', 'scripts.cbz_watcher'), tmp_path,
                      {'SYSTEMROOT': os.environ['SYSTEMROOT']}, files,
                      'watcher-exit-v1', lambda code: 'succeeded' if code == 0 else 'failed',
                      watcher_start=BINDING)
    request = VerifiedRequest('watcher', 'tester', spec.seal_document(), kind='service',
                              readonly=False, dry_run=False, effects=('service',))
    observers, owners, calls, releases = [], [], [], []
    def observer(operation=None, **kwargs):
        value = w.WatcherObserver(operation=operation or (lambda *a, **k: stopped()), **kwargs)
        observers.append(value)
        return value
    def store(request=request, **kwargs):
        return JobStore(state, verifier=lambda _: request, **kwargs)
    def birth(*args, **kwargs):
        calls.append((args, kwargs))
        raise win32.NativeLaunchError('fixture recorder', 5, child_created=False)
    monkeypatch.setattr(win32, 'launch', birth)
    def start(db, row, obs=None, registry=None):
        owner = r.Runner.start(db, row['job_id'], row['nonce'],
                               registry=registry or (lambda _: spec), watcher_start_observer=obs)
        owners.append(owner)
        return owner
    yield state, spec, request, observer, store, start, calls, releases
    for release in releases:
        release.set()
    for value in observers:
        assert value.close()
    for owner in owners:
        settle(owner)
        assert owner.claim._closed
    state.close()


def rows(state):
    with dal.connection_scope(state.path / 'console.sqlite3', readonly=True) as db:
        return db.execute('SELECT * FROM jobs').fetchall()


def test_post_fsync_probe_ignores_a_cached_stopped_display(fixture, monkeypatch):
    state, _, _, observer, store, _, _, _ = fixture
    running, attempts = [False], []
    def operation(*a, **k):
        attempts.append(1)
        return stopped(state='running', owner='external', pid=123) if running[0] else stopped()
    obs = observer(operation)
    assert obs.get()['state'] == 'stopped'
    original = os.fsync
    def changed(fd):
        original(fd)
        running[0] = True
    monkeypatch.setattr(os, 'fsync', changed)
    db = store(watcher_start_observer=obs, watcher_observation=lambda: False)
    with pytest.raises(JobRefused, match='^WATCHER_RUNNING:watcher_not_absent$'):
        db.admit({})
    assert len(attempts) == 2 and not rows(state)
    assert len(list((state.path / 'jobs').glob('*/command.json'))) == 1


def test_fresh_native_io_is_after_readback_and_outside_the_write_transaction(fixture):
    state, _, _, observer, store, _, _, _ = fixture
    attempts = []
    def operation(*a, **k):
        commands = list((state.path / 'jobs').glob('*/command.json'))
        assert len(commands) == 1 and json.loads(commands[0].read_bytes())['tool_id'] == 'watcher'
        # A second writer can acquire SQLite here: no scan runs inside BEGIN IMMEDIATE.
        with sqlite3.connect(state.path / 'console.sqlite3', timeout=.1) as check:
            check.execute('BEGIN IMMEDIATE'); check.rollback()
        assert not rows(state)
        attempts.append(1)
        return stopped()
    db = store(watcher_start_observer=observer(operation),
               watcher_observation=lambda: pytest.fail('legacy callback is not watcher authority'))
    assert db.admit({})['state'] == 'admitted' and attempts == [1]


@pytest.mark.parametrize('invalid', [None, False, {}, lambda: False])
def test_legacy_false_or_browser_shaped_authority_cannot_admit_a_watcher(fixture, invalid):
    state, _, _, _, store, _, _, _ = fixture
    with pytest.raises(JobRefused, match='^WATCHER_RUNNING:observation_unavailable$'):
        store(watcher_start_observer=invalid, watcher_observation=lambda: False).admit({})
    assert not rows(state)


@pytest.mark.parametrize('invalid', [False, {'cached': False, 'state': 'stopped'}])
def test_even_an_internal_adapter_cannot_return_a_boolean_or_dto(fixture, monkeypatch, invalid):
    state, _, _, observer, store, _, _, _ = fixture
    obs = observer()
    monkeypatch.setattr(obs, 'fresh_absence', lambda _: invalid)
    with pytest.raises(JobRefused, match='^WATCHER_RUNNING:watcher_evidence_invalid$'):
        store(watcher_start_observer=obs).admit({})
    assert not rows(state)


@pytest.mark.parametrize('change', [dict(kind='task'), dict(readonly=True), dict(dry_run=True),
                                   dict(effects=()), dict(seal={'version': 1})])
def test_only_the_verified_service_classification_can_select_fresh_authority(fixture, change):
    state, _, request, observer, store, _, _, _ = fixture
    with pytest.raises(JobRefused, match='^INVALID_WATCHER_START_REQUEST$'):
        store(request=replace(request, **change), watcher_start_observer=observer()).admit({})
    assert not (state.path / 'jobs').exists()


def test_watcher_absence_does_not_grant_normal_maintenance_permission(fixture):
    _, _, _, observer, store, _, _, _ = fixture
    obs = observer(lambda *a, **k: pytest.fail('maintenance must not use the start observer'))
    request = VerifiedRequest('maintenance', 'tester', {'fixture': True}, readonly=False, dry_run=False)
    with pytest.raises(JobRefused, match='WATCHER_UNKNOWN'):
        store(request=request, watcher_start_observer=obs).admit({})


def _push(dry_run=False):
    return VerifiedRequest('tag_push', 'tester', {'fixture': True}, readonly=dry_run, dry_run=dry_run,
                           effects=('writes_files',))


def _watch_root(tmp_path):
    intake = tmp_path / 'intake'
    intake.mkdir()
    source = tmp_path / 'watcher_fixture.py'
    source.write_text(f'WATCH_FOLDER = {str(intake)!r}\nraise AssertionError("never import this fixture")\n')
    return read_watch_root(source)


def test_a_tag_push_is_admitted_when_the_watcher_is_freshly_absent(fixture, tmp_path):
    # The production server's legacy observation is always unknown, so without
    # this a normal push would be refused even with the watcher stopped.
    _, _, _, observer, store, _, _, _ = fixture
    root = _watch_root(tmp_path)
    obs = observer(lambda *a, **k: stopped(identity_key=root.mutex_name), source=root.source)
    row = store(request=_push(), watcher_start_observer=obs).admit({})
    assert (row['tool_id'], row['state'], row['readonly']) == ('tag_push', 'admitted', 0)


@pytest.mark.parametrize('seen', ['running', 'unknown', 'other root'])
def test_a_tag_push_is_refused_unless_the_watcher_is_freshly_absent(fixture, tmp_path, seen):
    state, _, _, observer, store, _, _, _ = fixture
    root = _watch_root(tmp_path)
    result = {'running': stopped(identity_key=root.mutex_name, state='running', owner='external'),
              'unknown': w.unknown(), 'other root': stopped()}[seen]
    obs = observer(lambda *a, **k: result, source=root.source)
    with pytest.raises(JobRefused, match='^WATCHER_RUNNING:'):
        store(request=_push(), watcher_start_observer=obs).admit({})
    with pytest.raises(JobRefused, match='^WATCHER_RUNNING:'):
        store(request=_push()).admit({})  # no observer at all
    assert rows(state) == []


def test_a_dry_run_push_never_asks_about_the_watcher(fixture):
    _, _, _, observer, store, _, _, _ = fixture
    obs = observer(lambda *a, **k: pytest.fail('a dry run must not observe the watcher'))
    row = store(request=_push(dry_run=True), watcher_start_observer=obs).admit({})
    assert (row['tool_id'], row['readonly']) == ('tag_push', 1)


def test_expiry_is_consumed_after_waiting_for_the_sqlite_write_slot(fixture, monkeypatch):
    state, _, _, observer, store, _, _, _ = fixture
    clock = [0.0]
    db = store(watcher_start_observer=observer(clock=lambda: clock[0]))
    original = db._write
    @contextmanager
    def delayed():
        with original() as connection:
            clock[0] = 6.0
            yield connection
    monkeypatch.setattr(db, '_write', delayed)
    with pytest.raises(JobRefused, match='^WATCHER_RUNNING:watcher_evidence_expired$'):
        db.admit({})
    assert not rows(state)


def test_admission_consumes_the_proof_instead_of_leaving_a_reusable_grant(fixture, monkeypatch):
    state, _, _, observer, store, _, _, _ = fixture
    obs = observer()
    proof = obs.fresh_absence(BINDING)
    monkeypatch.setattr(obs, 'fresh_absence', lambda _: proof)
    db = store(watcher_start_observer=obs)
    db.admit({})
    with pytest.raises(w.FreshObservationRefused, match='watcher_evidence_used'):
        proof.consume(BINDING)
    assert len(rows(state)) == 1


def test_commit_rechecks_compatibility_after_the_fresh_operation(fixture):
    state, _, _, observer, store, _, _, _ = fixture
    old = VerifiedRequest('fixture', 'tester', {}, readonly=True)
    prior = store(request=old).admit({})
    def operation(*a, **k):
        # Adversarial fixture ledger change; the OS exclusion normally prevents
        # other admissions, but a stale compatibility snapshot is still no grant.
        with sqlite3.connect(state.path / 'console.sqlite3') as connection:
            connection.execute('UPDATE jobs SET readonly=0 WHERE job_id=?', (prior['job_id'],))
        return stopped()
    with pytest.raises(JobRefused, match='WATCHER_UNKNOWN'):
        store(watcher_start_observer=observer(operation)).admit({})
    assert len(rows(state)) == 1


def test_two_watcher_admissions_serialize_and_only_one_service_is_committed(fixture):
    state, _, _, observer, store, _, _, _ = fixture
    attempts, results = [], []
    obs = observer(lambda *a, **k: (attempts.append(1), stopped())[1])
    db = store(watcher_start_observer=obs)
    barrier = threading.Barrier(3)
    def admit():
        barrier.wait()
        try:
            results.append(db.admit({})['state'])
        except JobRefused as error:
            results.append(str(error))
    callers = [threading.Thread(target=admit) for _ in range(2)]
    for caller in callers:
        caller.start()
    barrier.wait()
    for caller in callers:
        caller.join(3)
        assert not caller.is_alive()
    assert results.count('admitted') == 1 and len(rows(state)) == 1 and attempts == [1]


def test_authenticated_get_is_responsive_during_real_admission_fresh_work(fixture, tmp_path):
    from web_support import call, login, make_app
    _, _, _, observer, store, _, _, releases = fixture
    entered, release = threading.Event(), threading.Event()
    releases.append(release)
    def operation(*a, **k):
        entered.set(); release.wait(); return stopped()
    obs = observer(operation)
    db = store(watcher_start_observer=obs)
    web = tmp_path / 'web'; web.mkdir()
    app = make_app(web); app.watcher = obs
    auth, _ = login(app)
    results = []
    owner = threading.Thread(target=lambda: results.append(db.admit({})))
    owner.start()
    try:
        assert entered.wait(2)
        response = call(app, 'GET', '/api/watcher', headers=auth)
        assert response.status == 200 and response.json['reason'] == 'observation_in_progress'
        assert owner.is_alive() and not release.is_set()
    finally:
        release.set(); owner.join(3)
    assert not owner.is_alive() and results[0]['state'] == 'admitted'


def test_proof_consumption_redacts_an_internal_clock_failure(fixture):
    _, _, _, observer, _, _, _, _ = fixture
    broken = [False]
    def clock():
        if broken[0]:
            raise OSError('C:/private/clock')
        return 0.0
    proof = observer(clock=clock).fresh_absence(BINDING)
    broken[0] = True
    with pytest.raises(JobRefused, match='^WATCHER_RUNNING:observation_failed$'):
        gate.consume(proof, BINDING)


@pytest.mark.parametrize('kind', ['readonly', 'writer', 'service', 'uncertain'])
def test_ledger_compatibility_is_independent_of_a_fresh_negative(fixture, kind):
    state, _, _, observer, store, _, _, _ = fixture
    old = VerifiedRequest('fixture', 'tester', {}, kind='service' if kind == 'service' else 'task',
                          readonly=kind == 'readonly')
    db = store(request=old, watcher_observation=lambda: False)
    prior = db.admit({})
    if kind == 'uncertain':
        db.hold_uncertain(prior['job_id'], prior['nonce'], 1, actor='tester', reason='fixture')
    attempts = []
    obs = observer(lambda *a, **k: (attempts.append(1), stopped())[1])
    target = store(watcher_start_observer=obs)
    if kind == 'readonly':
        assert target.admit({})['kind'] == 'service' and attempts == [1]
    else:
        with pytest.raises(JobRefused):
            target.admit({})
        assert not attempts


def test_prebirth_observes_separately_after_final_reconstruction_and_log_setup(fixture, monkeypatch):
    _, spec, _, observer, store, start, calls, _ = fixture
    server = observer()
    db = store(watcher_start_observer=server)
    row = db.admit({})
    order = []
    original = r.JobLogs.create_writer
    def logs(*args, **kwargs):
        value = original(*args, **kwargs); order.append('logs'); return value
    monkeypatch.setattr(r.JobLogs, 'create_writer', logs)
    def registry(command):
        order.append('reconstruct'); return spec
    def operation(*a, **k):
        assert order == ['reconstruct', 'logs', 'reconstruct']
        order.append('fresh'); return stopped()
    owner = start(db, row, observer(operation), registry)
    assert order[-1] == 'fresh' and len(calls) == 1
    assert owner.process is None and owner.row['state'] == 'refused'  # recorder proves no birth
    assert not server._cancel.is_set()


@pytest.mark.parametrize('running', [None, True])
def test_admission_absence_cannot_replace_the_runner_fresh_check(fixture, running):
    _, _, _, observer, store, start, calls, _ = fixture
    db = store(watcher_start_observer=observer())
    row = db.admit({})
    obs = None if running is None else observer(lambda *a, **k: stopped(state='running', owner='external', pid=4))
    owner = start(db, row, obs)
    assert not calls and owner.row['state'] == 'refused'
    assert 'WATCHER_RUNNING' in owner.row['outcome']


@pytest.mark.parametrize('change', ['expired', 'stop', 'generation'])
def test_post_observation_identity_stop_and_deadline_refuse_before_attempt(fixture, monkeypatch, change):
    _, _, _, observer, store, start, calls, _ = fixture
    db = store(watcher_start_observer=observer())
    row = db.admit({})
    clock = [0.0]
    def operation(*a, **k):
        if change != 'expired':
            with db._write() as connection:
                field = 'stop_requested_ms=1' if change == 'stop' else 'state_version=state_version+1'
                connection.execute(f'UPDATE jobs SET {field} WHERE job_id=?', (row['job_id'],))
        return stopped()
    original = db.check_before_create
    def checked(*args):
        original(*args)
        if change == 'expired':
            clock[0] = 6.0
    monkeypatch.setattr(db, 'check_before_create', checked)
    owner = start(db, row, observer(operation, clock=lambda: clock[0]))
    assert not calls
    settle(owner)
    assert owner.row['state'] == ('uncertain' if change == 'generation' else 'refused')


def test_timed_out_runner_worker_retains_claim_until_actual_cleanup(fixture):
    _, _, _, observer, store, start, calls, releases = fixture
    db = store(watcher_start_observer=observer())
    row = db.admit({})
    entered, release = threading.Event(), threading.Event()
    releases.append(release)
    def operation(*a, **k):
        entered.set(); release.wait(); return stopped()
    obs = observer(operation, budget=.05)
    owner = start(db, row, obs)
    assert entered.is_set() and not calls and owner.row['state'] == 'refused'
    for _ in range(5):
        owner.tick()
        assert not owner.done and not owner.claim._closed
        assert owner.io is None, 'claim release was dispatched before observation cleanup'
    release.set()
    settle(owner)
    assert owner.claim._closed and obs._cache is None


@pytest.mark.parametrize('attempt', [1, 2])
def test_reconstruction_timeout_retains_observer_and_claim(fixture, monkeypatch, attempt):
    _, spec, _, observer, store, start, calls, releases = fixture
    db = store(watcher_start_observer=observer())
    row = db.admit({})
    entered, release = threading.Event(), threading.Event()
    releases.append(release)
    clock = [0.0]
    obs = observer(clock=lambda: clock[0], budget=.05)
    native_start = threading.Thread.start
    def started(thread):
        native_start(thread)
        if thread.name == 'watcher-observation':
            assert entered.wait(10), 'fixture worker did not enter'
            clock[0] = 1.0  # expire only after a live worker is proven
    monkeypatch.setattr(threading.Thread, 'start', started)
    counts = []
    def registry(command):
        counts.append(True)
        if len(counts) != attempt:
            return spec
        def held(deadline, cancelled):
            entered.set()
            assert release.wait(10), 'fixture release missing'
            return spec
        return obs._prepare_registry(held)
    owner = start(db, row, obs, registry)
    assert entered.is_set() and not calls and owner.row['state'] == 'refused'
    for _ in range(5):
        owner.tick()
        assert not owner.done and not owner.claim._closed and owner.io is None
    assert owner.watcher_start_observer is obs
    release.set()
    obs.wait_closed()
    settle(owner)
    assert owner.claim._closed and obs._cache is None


def test_missing_observer_refuses_before_any_watcher_reconstruction(fixture):
    _, _, _, observer, store, start, calls, _ = fixture
    db = store(watcher_start_observer=observer())
    row = db.admit({})
    def forbidden(command):
        raise AssertionError('parser must not run without an owned observer')
    owner = start(db, row, None, forbidden)
    assert not calls and owner.row['state'] == 'refused'
    assert 'WATCHER_RUNNING:observation_unavailable' in owner.row['outcome']


def test_ambiguous_native_attempt_after_both_gates_remains_uncertain(fixture, monkeypatch):
    _, _, _, observer, store, start, calls, _ = fixture
    db = store(watcher_start_observer=observer())
    row = db.admit({})
    def ambiguous(*args, **kwargs):
        calls.append(1)
        raise win32.NativeLaunchError('fixture ambiguous', 5, child_created=True)
    monkeypatch.setattr(win32, 'launch', ambiguous)
    owner = start(db, row, observer())
    settle(owner)
    assert calls == [1] and owner.row['state'] == 'uncertain'
