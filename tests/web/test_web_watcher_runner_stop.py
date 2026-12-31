"""Runner dispatch with temporary signal, native-child and observation-recorder cases."""
from dataclasses import replace
from types import SimpleNamespace
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
import pytest
from comic_automation.database import dal
from comic_automation.web.jobs import runner as r, stop_delivery
from comic_automation.web.jobs.launch_spec import WatcherStopBinding
from comic_automation.web.jobs.store import JobRefused, LockBusy
from test_web_watcher_stop_delivery import delivery, intent, runner_fixture  # noqa: F401

pytestmark=pytest.mark.skipif(os.name!='nt',reason='Windows retained private runner')


@pytest.fixture
def owner(delivery,runner_fixture):
    db,claim,previous,prepared=delivery
    clock=[0.]; observed=[]; killed=[]
    value=r.Runner(db,claim,clock=lambda:clock[0])
    value.spec=replace(runner_fixture[1],watcher_stop=WatcherStopBinding(),stop_policy='watcher-graceful-v1')
    value.row=previous; value.version=previous['state_version']; value.running_saved=True
    value.stop_launch=prepared
    value.process=SimpleNamespace(wait_root=lambda timeout:observed.append(1),active_processes=lambda:1,
                                  terminate=lambda:killed.append(1))
    yield value,clock,observed,killed
    if value.io is not None:
        value.io.thread.join(30)
        assert not value.io.thread.is_alive()


def collect(value):
    assert value.io is not None
    value.io.thread.join(30)
    assert not value.io.thread.is_alive()
    value._collect(value.clock())


def require_running(value,timeout=60):
    """Fail immediately on startup refusal, naming the persisted cause explicitly.

    reason tracks sticky uncertainty; a successful terminal refusal stores its
    exception in row.outcome and intentionally leaves reason unset. Select that
    field directly so pytest cannot hide it inside an abbreviated row repr.
    """
    from test_web_runner import until
    until(value,lambda:value.running_saved or value.reason is not None or value.terminal or value.done,
          timeout=timeout)
    if not value.running_saved or value.reason is not None:
        outcome=None if value.row is None else value.row.get('outcome')
        pytest.fail(f'Runner startup failed: phase={value.phase!r}; outcome={outcome!r}; reason={value.reason!r}',
                    pytrace=False)


def test_startup_refusal_reports_persisted_cause_without_polling(runner_fixture,monkeypatch):
    """The recorder proves no child; refusal is terminal, not sticky uncertainty."""
    _,spec,_,observer,store,start,_,_=runner_fixture
    db=store(watcher_start_observer=observer(clock=lambda:0.))
    row=db.admit({})
    value=start(db,row,observer(clock=lambda:0.),registry=lambda _:spec)
    assert value.terminal and value.phase=='refused' and value.reason is None
    assert 'fixture recorder' in value.row['outcome']
    def forbidden(): raise AssertionError('terminal refusal reached the polling watchdog')
    with monkeypatch.context() as patch:
        patch.setattr(value,'tick',forbidden)
        with pytest.raises(pytest.fail.Exception,match='Runner startup failed:.*fixture recorder'):
            require_running(value)


@pytest.mark.parametrize('running_saved',[False,True])
def test_startup_uncertainty_reports_its_cause_without_polling(running_saved):
    value=SimpleNamespace(running_saved=running_saved,reason='native observation failed',terminal=False,
                          done=False,phase='uncertain',row=None)
    with pytest.raises(pytest.fail.Exception,match='Runner startup failed:.*native observation failed'):
        require_running(value)


def test_tick_dispatches_real_delivery_and_adopts_only_after_worker_completion(owner):
    value,_,_,_=owner
    original=value.version
    value.tick(); collect(value)
    assert value.stop_delivered and value.version==original+1 and value.reason is None
    assert value.stop_launch.stop_file.exists() and value.phase=='running'
    assert value.row==value.store.get(value.claim.job_id) and not value.claim._closed
    events=value.store.events(value.claim.job_id)
    assert events[-1]['event']=='operator_stop_delivered'
    value._dispatch('refresh',value._refresh); collect(value)
    assert value.stop_delivered and value.reason is None
    assert value.store.events(value.claim.job_id)==events


@pytest.mark.parametrize('native_failure',[False,True])
def test_stalled_delivery_keeps_one_worker_and_native_polling(owner,monkeypatch,native_failure):
    value,clock,observed,killed=owner
    entered,release=threading.Event(),threading.Event(); fsync=stop_delivery.os.fsync
    def held(fd):
        entered.set(); assert release.wait(30); return fsync(fd)
    with monkeypatch.context() as patch:
        patch.setattr(stop_delivery.os,'fsync',held)
        value.tick()
        try:
            assert entered.wait(30)
            operation=value.io; version=value.version; before=len(observed)
            clock[0]=10.
            for _ in range(3): value.tick()
            assert value.io is operation and len(observed)>before
            assert not value.stop_delivered and value.version==version and not value.claim._closed
            assert value.stop_attempted is True
            assert value.reason is None and not killed
            if native_failure: value._uncertain('injected native failure')
        finally:
            release.set(); collect(value)
    assert value.stop_delivered
    assert value.reason==('injected native failure' if native_failure else None)


def test_partial_publication_failure_becomes_sticky_uncertainty(owner,monkeypatch):
    value,clock,_,killed=owner
    event=value.store._event
    def failed(db,row,name,*args):
        if name=='operator_stop_delivered': raise OSError('record failed')
        return event(db,row,name,*args)
    with monkeypatch.context() as patch:
        patch.setattr(value.store,'_event',failed)
        value.tick(); collect(value)
    assert value.reason.startswith('PERSISTENCE_FAILED:refresh:')
    assert not value.stop_delivered and value.stop_launch.stop_file.exists()
    assert value.stop_attempted is True
    clock[0]=1.; value.tick(); collect(value)
    assert value.uncertain_saved and value.row['state']=='uncertain' and not value.claim._closed
    assert not killed



def busy_lock(store, monkeypatch, *, allow=0):
    """Make the admission lock unavailable after *allow* more acquisitions."""
    lock, calls = store._lock, [0]
    def held(*args, **kwargs):
        calls[0] += 1
        if calls[0] > allow:
            raise LockBusy('JOB_LOCK_HELD')
        return lock(*args, **kwargs)
    monkeypatch.setattr(store, '_lock', held)
    return calls


def deliver(value):
    """Deliver the pending intent, so later refreshes only read."""
    value.tick(); collect(value)
    assert value.stop_delivered and value.reason is None


def refresh_at(value, clock, at):
    clock[0] = at; value._dispatch('refresh', value._refresh); collect(value)


def test_a_refresh_that_misses_the_lock_retries_instead_of_going_uncertain(owner, monkeypatch):
    """2026-12-30: one refresh missed the 5-second lock and stranded a live
    watcher as uncertain. A refresh only reads, so a miss is latency."""
    value, clock, _, killed = owner
    deliver(value)
    events = value.store.events(value.claim.job_id)
    with monkeypatch.context() as patch:
        calls = busy_lock(value.store, patch)
        refresh_at(value, clock, 1.)
        refresh_at(value, clock, 2.)
        assert calls[0] == 2
        assert value.reason is None and value.phase == 'running'
        assert value.refresh_deferred_since == 1.
    refresh_at(value, clock, 3.)
    assert value.reason is None and value.phase == 'running'
    assert value.refresh_deferred_since is None
    assert value.row == value.store.get(value.claim.job_id)
    assert value.store.events(value.claim.job_id) == events and not killed


def test_a_miss_on_the_second_read_of_an_unchanged_row_also_retries(owner, monkeypatch):
    """The refresh reads twice when the row hasn't moved: store.get, then the
    claimed-row read. This pins the second handler; the first test only
    reaches the first."""
    value, clock, _, killed = owner
    deliver(value)
    events = value.store.events(value.claim.job_id)
    with monkeypatch.context() as patch:
        calls = busy_lock(value.store, patch, allow=1)  # store.get passes, the claimed-row read misses
        refresh_at(value, clock, 1.)
        assert calls[0] == 2
        assert value.reason is None and value.phase == 'running'
        assert value.refresh_deferred_since == 1.
    assert value.store.events(value.claim.job_id) == events
    refresh_at(value, clock, 2.)
    assert value.reason is None and value.phase == 'running'
    assert value.refresh_deferred_since is None
    assert value.store.events(value.claim.job_id) == events and not killed


def test_a_lock_missing_for_the_whole_budget_still_becomes_uncertainty(owner, monkeypatch):
    value, clock, _, killed = owner
    deliver(value)
    with monkeypatch.context() as patch:
        busy_lock(value.store, patch)
        refresh_at(value, clock, 1.)
        refresh_at(value, clock, 1. + value.limits.refresh_lock - .5)
        assert value.reason is None
        refresh_at(value, clock, 1. + value.limits.refresh_lock)
    assert value.reason == 'REFRESH_LOCK_UNAVAILABLE' and value.phase == 'uncertain'
    clock[0] += 1.; value.tick(); collect(value)
    assert value.uncertain_saved and value.row['state'] == 'uncertain' and not killed


def test_a_busy_lock_during_stop_delivery_stays_a_failure(owner, monkeypatch):
    """Delivery writes the stop file and an event, so a lock miss part-way
    through can't be retried as if nothing happened."""
    value, clock, _, killed = owner
    with monkeypatch.context() as patch:
        busy_lock(value.store, patch, allow=1)  # the refresh read, then delivery
        value.tick(); collect(value)
    assert value.reason == 'PERSISTENCE_FAILED:refresh:LockBusy'
    assert value.stop_attempted is True and not value.stop_delivered and not killed

def test_arbitrary_row_movement_is_not_adopted(owner):
    value,_,_,_=owner
    with dal.connection_scope(value.store.database) as db:
        db.execute("UPDATE jobs SET outcome='changed' WHERE job_id=?",(value.claim.job_id,))
    value.tick(); collect(value)
    assert value.reason is not None and not value.stop_delivered
    assert not value.stop_launch.stop_file.exists()


def test_delivered_child_settlement_still_requires_real_native_proof(owner,monkeypatch):
    value,_,_,_=owner
    value.tick(); collect(value)
    monkeypatch.setattr(value,'_observe',lambda now:True)
    value.tick()
    collect(value)
    assert value.reason=='PERSISTENCE_FAILED:publish:JobRefused'
    assert not (value.stop_launch.stop_file.parent/'exit.json').exists()
    assert not value.terminal and not value.claim._closed


def test_graceful_policy_never_kills_descendants_after_root_exit(owner):
    value,clock,_,killed=owner
    value.process.wait_root=lambda timeout:0
    assert value._observe(0.) is False
    clock[0]=20.
    assert value._observe(20.) is False
    assert value.reason=='WATCHER_DESCENDANTS_REQUIRE_RECHECK' and not killed
    assert not value.claim._closed


def test_start_retains_the_exact_birth_time_stop_launch(runner_fixture):
    from test_web_watcher_v3_integration import admit_v3
    state,spec,observer,db,row,start,_,_=admit_v3(runner_fixture)
    value=start(db,row,observer(clock=lambda:0.),registry=lambda _:spec)
    job=state.path/'jobs'/row['job_id']; info=job.stat()
    assert value.stop_launch.stop_file==job/'stop.request'
    assert value.stop_launch.job_identity==(info.st_dev,info.st_ino)
    assert value.stop_launch.arguments==spec.arguments+('--stop-file',str(job/'stop.request'))


def test_wait_policy_does_not_gain_delivery(owner):
    value,_,_,_=owner
    value.spec=replace(value.spec,watcher_stop=None,stop_policy='wait')
    value.tick(); collect(value)
    assert value.reason=='STOP_OR_STATE_RECHECK_REQUIRED' and not value.stop_delivered
    assert not value.stop_launch.stop_file.exists()


def test_delivered_refresh_still_requires_a_live_claim(owner):
    value,_,_,_=owner
    value.tick(); collect(value); value.claim.close()
    with pytest.raises(JobRefused,match='LIVE_MATCHING_CLAIM_REQUIRED'):
        value._refresh()


def test_unchanged_refresh_refences_the_row_after_the_initial_read(owner,monkeypatch):
    value,_,_,_=owner
    value.tick(); collect(value)
    get=value.store.get
    def moved(job_id):
        snapshot=get(job_id)
        with dal.connection_scope(value.store.database) as db:
            db.execute("UPDATE jobs SET outcome='changed' WHERE job_id=?",(job_id,))
        return snapshot
    monkeypatch.setattr(value.store,'get',moved)
    with pytest.raises(JobRefused,match='^STOP_REFRESH_FENCED$'): value._refresh()


def test_nonrunning_wait_refresh_requires_recheck_even_without_intent(owner,monkeypatch):
    """V3 fences this earlier; the collector still protects legacy wait refresh."""
    value,_,_,_=owner
    value.spec=replace(value.spec,watcher_stop=None,stop_policy='wait')
    snapshot=dict(value.row,state='uncertain',stop_requested_ms=None)
    monkeypatch.setattr(value.store,'get',lambda job_id:snapshot)
    value.tick(); collect(value)
    assert value.reason=='STOP_OR_STATE_RECHECK_REQUIRED' and not value.stop_delivered
    assert not value.stop_launch.stop_file.exists()


@pytest.mark.parametrize('mode',['no_intent','delivered','finalize_race','undelivered_exit',
                               'late_archive_exists','late_old_corrupt','late_republish_io',
                               'late_changed_old','late_changed_archive'])
def test_natural_v3_exit_publishes_a_real_bound_receipt(tmp_path,monkeypatch,mode):
    """A disposable Python module stands in for the watcher; all native/log proof is real."""
    with_intent=mode=='delivered'
    from comic_automation.web import state_dir as sd, watcher_observer as w
    from comic_automation.web.jobs.launch_spec import FileSeal, LaunchSpec
    from comic_automation.web.jobs.store import JobStore, VerifiedRequest
    from test_web_watcher_start_gates import BINDING, stopped
    from test_web_runner import until
    from web_support import private_dir
    package=tmp_path/'scripts'; package.mkdir(); (package/'__init__.py').write_text('')
    source=package/'cbz_watcher.py'
    source.write_text("from pathlib import Path\nimport time\nprint('ready',flush=True)\n"
                      "while not Path('release').exists(): time.sleep(.01)\n")
    schema=tmp_path/'schema.json'; schema.write_text('{}')
    executable=Path(sys.executable)
    files=tuple(FileSeal(role,path,hashlib.sha256(path.read_bytes()).hexdigest()) for role,path in
                [('source',source),('registry',schema),('interpreter',executable)])
    spec=LaunchSpec(executable,('-X','utf8','-m','scripts.cbz_watcher'),tmp_path,
                   {'SYSTEMROOT':os.environ['SYSTEMROOT']},files,'watcher-exit-v1',
                   lambda code:'succeeded' if code==0 else 'failed',
                   watcher_start=BINDING,watcher_stop=WatcherStopBinding(),stop_policy='watcher-graceful-v1')
    state=sd.open_state_dir(private_dir(tmp_path/'state'),environ={})
    # Receipt races do not measure observation freshness. Freeze only these
    # fixture observers' logical clocks; native/log deadlines remain real.
    server_observer=w.WatcherObserver(operation=lambda *a,**k:stopped(),clock=lambda:0.)
    runner_observer=w.WatcherObserver(operation=lambda *a,**k:stopped(),clock=lambda:0.)
    value=None
    try:
        request=VerifiedRequest('watcher','fixture',spec.seal_document(),kind='service',
                                readonly=False,dry_run=False,effects=('service',))
        store=JobStore(state,verifier=lambda _:request,watcher_start_observer=server_observer)
        row=store.admit({})
        value=r.Runner.start(store,row['job_id'],row['nonce'],registry=lambda _:spec,
                             watcher_start_observer=runner_observer)
        require_running(value)
        # Force an actual unchanged refresh while the child is held alive.
        value.next_refresh=0; value.tick()
        assert value.io is not None and value.io.kind=='refresh'
        collect(value)
        assert value.stop_delivered is False and value.row['stop_requested_ms'] is None
        if with_intent:
            from comic_automation.web.jobs.stop_intent import record_stop_intent
            record_stop_intent(store,row['job_id'],row['nonce'],value.version,actor='fixture')
            value.next_refresh=0; value.tick(); collect(value)
            assert value.stop_delivered is True and value.reason is None
        running_snapshot=dict(value.row)
        old_receipts=[]; final_snapshots=[]
        if mode=='undelivered_exit':
            from comic_automation.web.jobs.stop_intent import record_stop_intent
            record_stop_intent(store,row['job_id'],row['nonce'],value.version,actor='undelivered fixture')
        if mode=='finalize_race' or mode.startswith('late_'):
            from comic_automation.web.jobs.stop_intent import record_stop_intent
            publish=r.receipts.publish
            def accepted_after_publication(*args,**kwargs):
                if old_receipts and mode=='late_republish_io': raise OSError('replacement publication failed')
                result=publish(*args,**kwargs)
                if not old_receipts:
                    root=state.path/'jobs'/row['job_id']
                    old_receipts.append((root/'exit.json').read_bytes())
                    record_stop_intent(store,row['job_id'],row['nonce'],value.version,actor='late fixture')
                    if mode=='late_archive_exists': (root/'exit.before_stop.json').write_bytes(b'occupied')
                    if mode=='late_old_corrupt': (root/'exit.json').write_bytes(b'corrupt')
                return result
            monkeypatch.setattr(r.receipts,'publish',accepted_after_publication)
            if mode=='late_changed_old':
                from comic_automation.web.jobs import late_receipt
                record=late_receipt.record_undelivered_exit
                def changed_old(*args,**kwargs):
                    result=record(*args,**kwargs)
                    (state.path/'jobs'/row['job_id']/'exit.json').write_bytes(b'changed after verification')
                    return result
                monkeypatch.setattr(late_receipt,'record_undelivered_exit',changed_old)
            if mode=='late_changed_archive':
                from comic_automation.web.jobs import late_receipt
                rename=late_receipt.os.rename
                def changed_archive(source,target):
                    rename(source,target)
                    if Path(target).name=='exit.before_stop.json': Path(target).write_bytes(b'changed archive')
                monkeypatch.setattr(late_receipt.os,'rename',changed_archive)
            finalize=store.finalize
            def captured_finalization(*args,**kwargs):
                final_snapshots.append(store.get(row['job_id']))
                return finalize(*args,**kwargs)
            monkeypatch.setattr(store,'finalize',captured_finalization)
        (tmp_path/'release').touch()
        if mode=='undelivered_exit':
            # Natural exit and durable logs win before the runner next dispatches.
            assert value.process.wait_root(30)==0
            value.pump.reader.join(30); value.pump.writer.join(30)
            assert not value.pump.reader.is_alive() and not value.pump.writer.is_alive()
            until(value,lambda:value.published or value.reason is not None,timeout=60)
            assert value.published and value.reason is None
            running_snapshot=dict(value.row)  # adopted version before the finalize result is collected
        until(value,lambda:value.done,timeout=60)
        if mode.startswith('late_'):
            assert value.row['state']=='uncertain' and value.row['stop_requested_ms'] is not None
            assert value.reason=='PERSISTENCE_FAILED:finalize:JobRefused'
            root=state.path/'jobs'/row['job_id']
            if mode=='late_archive_exists':
                assert (root/'exit.before_stop.json').read_bytes()==b'occupied'
                assert all(e['event']!='operator_stop_not_delivered' for e in store.events(row['job_id']))
            if mode=='late_old_corrupt': assert (root/'exit.json').read_bytes()==b'corrupt'
            if mode=='late_republish_io':
                assert (root/'exit.before_stop.json').read_bytes()==old_receipts[0]
                assert not (root/'exit.json').exists()
            if mode=='late_changed_old':
                assert (root/'exit.json').read_bytes()==b'changed after verification'
                assert not (root/'exit.before_stop.json').exists()
            if mode=='late_changed_archive':
                assert (root/'exit.before_stop.json').read_bytes()==b'changed archive'
                assert not (root/'exit.json').exists()
                assert all(e['event']!='receipt_archived_before_stop' for e in store.events(row['job_id']))
            return
        if mode=='finalize_race':
            running_snapshot=final_snapshots[-1]
            archive=state.path/'jobs'/row['job_id']/'exit.before_stop.json'
            assert archive.read_bytes()==old_receipts[0]
            archived=json.loads(archive.read_bytes())
            assert archived['version']==1 and archived['stop']=={'requested':False,'delivered':False}
            assert any(e['event']=='receipt_archived_before_stop' for e in store.events(row['job_id']))
        assert value.row['state']=='succeeded' and value.reason is None
        assert value.stop_delivered is with_intent
        receipt=json.loads((state.path/'jobs'/row['job_id']/'exit.json').read_bytes())
        requested=with_intent or mode in ('undelivered_exit','finalize_race')
        assert receipt['version']==(2 if requested else 1)
        assert receipt['stop']=={'requested':requested,'delivered':with_intent}
        if requested:
            assert receipt['kind']=='child_exit' and receipt['state_identity']==list(store.identity)
            assert receipt['stop_evidence']['intent_version']==running_snapshot['state_version']
        if mode=='undelivered_exit':
            assert receipt['stop_evidence']['publication_outcome']=='child_exited_before_dispatch'
            assert all(receipt['stop_evidence'][key] is None for key in
                       ('delivered_ms','delivery_event_seq','signal_sha256'))
        recovered,_=r.receipts.read_for_recovery(store,running_snapshot,spec.outcome_mapper)
        assert recovered==receipt  # bytes-only recovery validator, never native authority
        if requested:
            from comic_automation.web.jobs.store import _json
            receipt_path=state.path/'jobs'/row['job_id']/'exit.json'
            raw=receipt_path.read_bytes()
            try:
                for change in ({'stop':{'requested':False,'delivered':False}},
                               {'state_identity':[1,1]},{'kind':'prebirth_stop'}):
                    receipt_path.write_text(_json(dict(receipt,**change)),encoding='utf-8')
                    with pytest.raises(JobRefused,match='^EXIT_RECEIPT_MISMATCH$'):
                        r.receipts.read_for_recovery(store,running_snapshot,spec.outcome_mapper)
            finally:
                receipt_path.write_bytes(raw)
        assert receipt['logs']['complete'] and receipt['descendants']['active_processes']==0
        assert (state.path/'jobs'/row['job_id']/'stop.request').exists() is with_intent
    finally:
        (tmp_path/'release').touch()
        if value is not None: until(value,lambda:value.done,timeout=60)
        assert runner_observer.close() and server_observer.close()
        state.close()
