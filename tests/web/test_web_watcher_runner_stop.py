"""Actual runner dispatch and temporary signal; native observation is a recorder."""
from dataclasses import replace
from types import SimpleNamespace
import os
import threading
import pytest
from comic_automation.database import dal
from comic_automation.web.jobs import runner as r, stop_delivery
from comic_automation.web.jobs.launch_spec import WatcherStopBinding
from comic_automation.web.jobs.store import JobRefused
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
    clock[0]=1.; value.tick(); collect(value)
    assert value.uncertain_saved and value.row['state']=='uncertain' and not value.claim._closed
    assert not killed


def test_arbitrary_row_movement_is_not_adopted(owner):
    value,_,_,_=owner
    with dal.connection_scope(value.store.database) as db:
        db.execute("UPDATE jobs SET outcome='changed' WHERE job_id=?",(value.claim.job_id,))
    value.tick(); collect(value)
    assert value.reason is not None and not value.stop_delivered
    assert not value.stop_launch.stop_file.exists()


def test_delivered_child_settlement_cannot_publish_a_v1_receipt(owner,monkeypatch):
    value,_,_,_=owner
    value.tick(); collect(value)
    monkeypatch.setattr(value,'_observe',lambda now:True)
    def forbidden(*args,**kwargs): raise AssertionError('v1 receipt after Stop')
    monkeypatch.setattr(r.receipts,'publish',forbidden)
    value.tick()
    assert value.reason=='STOP_RECEIPT_PROTOCOL_REQUIRED' and value.io is None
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
