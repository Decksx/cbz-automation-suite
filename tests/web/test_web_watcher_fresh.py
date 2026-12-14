"""Fresh native absence shares the display worker; it never grants ledger admission.

Fixed operations and explicit events exercise cache bypass, retained work,
one-use proof and deadlines. The native integration uses only a temporary root
and a fixed scan; no real watcher or machine-wide scan is started.
"""
from contextlib import contextmanager
import os
import threading
import time

import pytest

from comic_automation.web.jobs.launch_spec import WatcherStartBinding
from comic_automation.web import watcher_observer as w

BINDING = WatcherStartBinding((11, 22), 'Global\\CBZWatcher-b-16')


def stopped(**changes):
    result = w.unknown()
    result.update(state='stopped', owner='none', scan_ok=True, reason=None,
                  identity_key=BINDING.identity_key, observed_via=['watch_root', 'mutex', 'cim'])
    result.update(changes)
    return result


@contextmanager
def service(operation=None, **kwargs):
    observer = w.WatcherObserver(operation=operation or (lambda *a, **k: stopped()), **kwargs)
    try:
        yield observer
    finally:
        assert observer.close()


def test_cache_is_not_authority_and_a_new_negative_result_refuses():
    calls = []
    def operation(*args, **kwargs):
        calls.append(1)
        return stopped() if len(calls) == 1 else stopped(state='running', owner='external', pid=42)
    with service(operation) as observer:
        assert observer.get()['state'] == 'stopped'
        assert observer.get()['cached'] is True and len(calls) == 1
        with pytest.raises(w.FreshObservationRefused, match='^watcher_not_absent$'):
            observer.fresh_absence(BINDING)
        assert len(calls) == 2


def test_each_request_reobserves_and_issues_only_one_use():
    calls = []
    def operation(*args, **kwargs):
        calls.append(1)
        return stopped()
    with service(operation) as observer:
        first = observer.fresh_absence(BINDING)
        assert first.consume(BINDING) is False
        with pytest.raises(w.FreshObservationRefused, match='^watcher_evidence_used$'):
            first.consume(BINDING)
        assert observer.get()['cached'] is True and len(calls) == 1
        assert observer.fresh_absence(BINDING).consume(BINDING) is False
        assert len(calls) == 2


@pytest.mark.parametrize('changes', [
    {'state': 'running'}, {'state': 'unverified'}, {'state': 'unknown'},
    {'owner': 'external'}, {'scan_ok': False}, {'scan_ok': 1},
    {'reason': 'C:/private/failure'},
])
def test_incomplete_or_non_absent_evidence_never_issues_a_proof(changes):
    with service(lambda *a, **k: stopped(**changes)) as observer:
        with pytest.raises(w.FreshObservationRefused) as error:
            observer.fresh_absence(BINDING)
        assert str(error.value) == 'watcher_not_absent'
        assert 'private' not in str(error.value)


@pytest.mark.parametrize('changes', [
    {'pid': 42}, {'job_id': 'someone'}, {'display_command': 'private'},
    {'observed_via': ['cim']}, {'extra': True},
])
def test_half_understood_completed_evidence_cannot_authorize(changes):
    with service(lambda *a, **k: stopped(**changes)) as observer:
        with pytest.raises(w.FreshObservationRefused, match='^watcher_evidence_invalid$'):
            observer.fresh_absence(BINDING)


def test_a_missing_field_is_not_inferred_from_a_null_default():
    def operation(*args, **kwargs):
        result = stopped()
        del result['pid']
        return result
    with service(operation) as observer:
        with pytest.raises(w.FreshObservationRefused, match='^watcher_evidence_invalid$'):
            observer.fresh_absence(BINDING)


def test_replaced_native_root_cannot_match_the_admitted_binding():
    with service(lambda *a, **k: stopped(identity_key='Global\\CBZWatcher-3-4')) as observer:
        with pytest.raises(w.FreshObservationRefused, match='^watcher_root_changed$'):
            observer.fresh_absence(BINDING)


@pytest.mark.parametrize('now', [5.0, 6.0, -1.0])
def test_consumption_rechecks_deadline_and_monotonic_direction(now):
    clock = [0.0]
    with service(clock=lambda: clock[0]) as observer:
        proof = observer.fresh_absence(BINDING)
        clock[0] = now
        with pytest.raises(w.FreshObservationRefused, match='^watcher_evidence_expired$'):
            proof.consume(BINDING)
        clock[0] = 0.0
        with pytest.raises(w.FreshObservationRefused, match='^watcher_evidence_used$'):
            proof.consume(BINDING)


def test_wrong_binding_burns_proof_and_json_is_not_a_binding():
    with service() as observer:
        proof = observer.fresh_absence(BINDING)
        other = WatcherStartBinding((11, 23), 'Global\\CBZWatcher-b-17')
        with pytest.raises(w.FreshObservationRefused, match='^watcher_root_changed$'):
            proof.consume(other)
        with pytest.raises(w.FreshObservationRefused, match='^watcher_evidence_used$'):
            proof.consume(BINDING)
        with pytest.raises(w.FreshObservationRefused, match='^watcher_binding_invalid$'):
            observer.fresh_absence(BINDING.document())


def test_a_proof_fingerprints_values_rather_than_aliasing_the_binding():
    binding = WatcherStartBinding((11, 22), 'Global\\CBZWatcher-b-16')
    with service() as observer:
        proof = observer.fresh_absence(binding)
        # Even a trusted caller defeating frozen-dataclass discipline cannot
        # change the root fingerprint retained by an already issued proof.
        object.__setattr__(binding, 'root_identity', (11, 23))
        object.__setattr__(binding, 'identity_key', 'Global\\CBZWatcher-b-17')
        with pytest.raises(w.FreshObservationRefused, match='^watcher_root_changed$'):
            proof.consume(binding)


def test_shutdown_invalidates_both_outstanding_and_new_proof():
    observer = w.WatcherObserver(operation=lambda *a, **k: stopped())
    proof = observer.fresh_absence(BINDING)
    assert observer.close()
    with pytest.raises(w.FreshObservationRefused, match='^observation_unavailable$'):
        proof.consume(BINDING)
    with pytest.raises(w.FreshObservationRefused, match='^observation_unavailable$'):
        observer.fresh_absence(BINDING)


def test_only_one_concurrent_consumer_can_use_a_proof():
    with service() as observer:
        proof = observer.fresh_absence(BINDING)
        barrier, results = threading.Barrier(3), []
        def consume():
            barrier.wait()
            try:
                results.append(proof.consume(BINDING))
            except w.FreshObservationRefused as exc:
                results.append(str(exc))
        threads = [threading.Thread(target=consume) for _ in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(2)
            assert not thread.is_alive()
        assert results.count(False) == 1 and results.count('watcher_evidence_used') == 1


def test_busy_fresh_work_shares_the_display_slot_and_does_not_queue():
    entered, release = threading.Event(), threading.Event()
    calls, result = [], []
    def operation(*args, **kwargs):
        calls.append(1)
        if len(calls) > 1:
            entered.set()
            release.wait()
        return stopped()
    with service(operation) as observer:
        observer.get()  # completed cache for the display, not fresh authority
        def fresh():
            try:
                result.append(observer.fresh_absence(BINDING))
            except Exception as exc:
                result.append(exc)
        caller = threading.Thread(target=fresh)
        caller.start()
        try:
            assert entered.wait(2)
            assert observer.get()['cached'] is True  # GET remains responsive
            for _ in range(10):
                with pytest.raises(w.FreshObservationRefused, match='^observation_in_progress$'):
                    observer.fresh_absence(BINDING)
            assert len(calls) == 2
        finally:
            release.set()
            caller.join(2)
        assert not caller.is_alive() and len(result) == 1
        assert result[0].consume(BINDING) is False


def test_timed_out_worker_retains_slot_and_late_result_does_not_authorize():
    entered, release = threading.Event(), threading.Event()
    calls = []
    def operation(*args, **kwargs):
        calls.append(1)
        entered.set()
        release.wait()
        return stopped()
    observer = w.WatcherObserver(operation=operation, budget=.05)
    try:
        with pytest.raises(w.FreshObservationRefused, match='^observation_timeout$'):
            observer.fresh_absence(BINDING)
        assert entered.wait(1)
        for _ in range(10):
            with pytest.raises(w.FreshObservationRefused, match='^observation_in_progress$'):
                observer.fresh_absence(BINDING)
        assert len(calls) == 1 and observer.get()['reason'] == 'observation_in_progress'
        assert observer.close(0) is False
    finally:
        release.set()
        observer.wait_closed()
    assert observer._cache is None


def test_operation_failure_is_redacted_and_cannot_issue_evidence():
    def operation(*args, **kwargs):
        raise OSError('C:/private/path')
    with service(operation) as observer:
        with pytest.raises(w.FreshObservationRefused, match='^watcher_not_absent$') as error:
            observer.fresh_absence(BINDING)
        assert 'private' not in str(error.value)


def test_a_start_exception_after_thread_birth_retains_the_shared_slot(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []
    original = threading.Thread.start
    def operation(*args, **kwargs):
        calls.append(1)
        entered.set(); release.wait(); return stopped()
    def started_then_failed(thread):
        original(thread)
        if thread.name == 'watcher-observation':
            assert entered.wait(2)
            raise RuntimeError('private/thread-start')
    observer = w.WatcherObserver(operation=operation)
    monkeypatch.setattr(threading.Thread, 'start', started_then_failed)
    try:
        with pytest.raises(w.FreshObservationRefused, match='^observation_failed$'):
            observer.fresh_absence(BINDING)
        with pytest.raises(w.FreshObservationRefused, match='^observation_in_progress$'):
            observer.fresh_absence(BINDING)
        assert observer.get()['reason'] == 'observation_in_progress' and calls == [1]
    finally:
        release.set()
        observer.wait_closed()


def test_an_expired_completed_operation_cannot_issue_or_cache_evidence():
    clock = [0.0]
    def operation(*args, **kwargs):
        clock[0] = 6.0
        return stopped()
    with service(operation, clock=lambda: clock[0]) as observer:
        with pytest.raises(w.FreshObservationRefused, match='^observation_timeout$'):
            observer.fresh_absence(BINDING)
        assert observer._cache is None


@pytest.mark.skipif(os.name != 'nt', reason='Windows native mutex and directory identity')
def test_real_temporary_root_mutex_recheck_worker_and_proof_compose(tmp_path):
    from comic_automation.library.watcher_instance import watcher_instance_lock
    from comic_automation.web.watcher_mutex import read_watch_root
    from comic_automation.web.watcher_process import ScanEvidence
    intake = tmp_path / 'intake'; intake.mkdir()
    source = tmp_path / 'fixture.py'; source.write_text(f'WATCH_FOLDER = {str(intake)!r}\n')
    root = read_watch_root(source)
    binding = WatcherStartBinding(root.identity, root.mutex_name)
    # Includes the actual watcher's key format, not only two display helpers.
    with watcher_instance_lock(intake) as owned:
        assert owned.mutex_name == binding.identity_key
    def operation(deadline, cancelled, source):
        return w.observe(deadline, cancelled, source=source,
                         scanner=lambda *args: ScanEvidence('clear'))
    with service(operation, source=source) as observer:
        assert observer.fresh_absence(binding).consume(binding) is False
        assert observer.get()['observed_via'] == ['watch_root', 'mutex', 'cim']


def test_authenticated_get_does_not_wait_for_admission_exclusion(tmp_path):
    from comic_automation.web import state_dir as sd
    from comic_automation.web.jobs.store import JobStore
    from web_support import call, login, make_app, private_dir
    entered, release, returned = threading.Event(), threading.Event(), threading.Event()
    results, responses = [], []
    state = sd.open_state_dir(private_dir(tmp_path / 'state'), environ={})
    store = JobStore(state)
    web = tmp_path / 'web'; web.mkdir()
    app = make_app(web)
    def operation(*args, **kwargs):
        entered.set(); release.wait(); return stopped()
    with service(operation) as observer:
        app.watcher = observer
        auth, _ = login(app)
        def admission():
            try:
                with store._home():
                    results.append(observer.fresh_absence(BINDING).consume(BINDING))
            except Exception as exc:
                results.append(exc)
        def display():
            responses.append(call(app, 'GET', '/api/watcher', headers=auth))
            returned.set()
        owner = threading.Thread(target=admission)
        reader = threading.Thread(target=display)
        owner.start()
        try:
            assert entered.wait(2)
            reader.start()
            assert returned.wait(1), 'GET waited for admission exclusion'
            assert owner.is_alive() and not release.is_set()
            assert responses[0].status == 200
            assert responses[0].json['reason'] == 'observation_in_progress'
        finally:
            release.set()
            owner.join(2)
            if reader.ident is not None:
                reader.join(2)
            state.close()
        assert not owner.is_alive() and results == [False]
