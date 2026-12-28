"""Internal intent on temporary ledgers; no signal, watcher or runner birth."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
import threading
import pytest
from comic_automation.database import dal
from comic_automation.web.state_dir import StateDirRefused
from comic_automation.web.jobs import actions, win32
from comic_automation.web.jobs.launch_spec import WatcherStopBinding
from comic_automation.web.jobs.stop_intent import record_stop_intent
from comic_automation.web.jobs.store import JobRefused, VerifiedRequest
from test_web_watcher_start_gates import fixture as runner_fixture  # noqa: F401

pytestmark = pytest.mark.skipif(os.name != 'nt',reason='Windows private ledger/claim')


@pytest.fixture
def intent(runner_fixture):
    state, spec, _, observer, store, *_ = runner_fixture
    spec = replace(spec,watcher_stop=WatcherStopBinding(),stop_policy='watcher-graceful-v1')
    request = VerifiedRequest('watcher','fixture',spec.seal_document(),kind='service',readonly=False,
                              dry_run=False,effects=('service',))
    db = store(request=request,watcher_start_observer=observer(clock=lambda:0.),clock_ms=lambda:1000)
    row = db.admit({})
    claim = db.claim(row['job_id'],row['nonce'],win32.current_identity())
    try: yield state,db,db.get(row['job_id']),claim
    finally: claim.close()


def request(intent, row=None, actor='David'):
    _,db,original,_ = intent; row = original if row is None else row
    return record_stop_intent(db,row['job_id'],row['nonce'],row['state_version'],actor=actor)


@pytest.mark.parametrize('state',['claimed','running'])
def test_intent_preserves_holding_state_and_identity_but_is_durable_once(intent,state):
    home,db,row,claim = intent
    if state == 'running':
        row = db.mark_running(claim,2,replace(claim.runner,pid=claim.runner.pid+1))
    before_events = db.events(row['job_id'])
    result = request(intent,row)
    assert result['state'] == state and result['state_version'] == row['state_version']+1
    assert result['stop_requested_ms'] == 1000 and result['outcome'] is None
    for key in ('nonce','runner_pid','child_pid','command_digest','seal_digest'):
        assert result[key] == row[key]
    event = db.events(row['job_id'])[-1]
    assert event['event'] == 'operator_stop_requested' and event['actor'] == 'David'
    assert event['state_version'] == result['state_version']
    assert len(db.events(row['job_id'])) == len(before_events)+1
    assert db.get(row['job_id']) == result and not claim._closed
    assert not (home.path/'jobs'/row['job_id']/'stop.request').exists()


def test_stale_repeat_fences_and_current_repeat_is_unchanged(intent):
    _,db,row,_ = intent; accepted = request(intent)
    with pytest.raises(JobRefused,match='^ACTION_FENCED$'): request(intent)
    events = db.events(row['job_id'])
    assert request(intent,accepted,actor='another operator') == accepted
    assert db.events(row['job_id']) == events


@pytest.mark.parametrize('key,value',[('nonce','b'*32),('state_version',1),('state_version',True)])
def test_wrong_binding_or_version_has_no_intent_or_event(intent,key,value):
    _,db,row,_ = intent; changed = dict(row); changed[key] = value
    before = db.get(row['job_id']),db.events(row['job_id'])
    with pytest.raises(JobRefused): request(intent,changed)
    assert before == (db.get(row['job_id']),db.events(row['job_id']))


@pytest.mark.parametrize('change',['version','identity'])
def test_command_read_is_outside_write_transaction_and_row_is_refenced(intent,monkeypatch,change):
    _,db,row,_ = intent; original = db._command_document
    def changed(*a):
        result = original(*a)
        with dal.connection_scope(db.database) as connection:
            connection.execute('BEGIN IMMEDIATE')
            if change == 'version':
                connection.execute('UPDATE jobs SET state_version=state_version+1 WHERE job_id=?',(row['job_id'],))
            else:
                connection.execute("UPDATE jobs SET runner_created_at='1' WHERE job_id=?",(row['job_id'],))
            connection.commit()
        return result
    monkeypatch.setattr(db,'_command_document',changed)
    with pytest.raises(JobRefused,match='^ACTION_FENCED$'): request(intent)
    assert db.get(row['job_id'])['stop_requested_ms'] is None


def test_event_failure_cannot_commit_partial_intent(intent,monkeypatch):
    _,db,row,_ = intent
    def failed(*a): raise OSError('event storage failed')
    monkeypatch.setattr(db,'_event',failed)
    before = db.get(row['job_id']),db.events(row['job_id'])
    with pytest.raises(OSError): request(intent)
    assert before == (db.get(row['job_id']),db.events(row['job_id']))


def test_current_repeat_needs_no_new_file_io(intent):
    home,db,row,_ = intent; accepted = request(intent)
    (home.path/'jobs'/row['job_id']/'command.json').unlink()
    assert request(intent,accepted) == accepted


def test_corrupt_command_cannot_record_intent(intent):
    home,db,row,_ = intent
    path = home.path/'jobs'/row['job_id']/'command.json'; path.write_bytes(path.read_bytes()+b' ')
    before = db.get(row['job_id']),db.events(row['job_id'])
    with pytest.raises(JobRefused,match='^COMMAND_DIGEST_CHANGED$'): request(intent)
    assert before == (db.get(row['job_id']),db.events(row['job_id']))


def test_job_replaced_by_a_junction_during_command_validation_cannot_record_intent(intent,monkeypatch):
    """The selected private path must still be safe after the bounded command read."""
    import _winapi
    home,db,row,_ = intent
    job = home.path/'jobs'/row['job_id']
    saved = job.with_name(job.name+'-saved')
    original = db._command_document
    def replaced(*args):
        command = original(*args)
        job.rename(saved)
        _winapi.CreateJunction(str(saved),str(job))
        return command
    monkeypatch.setattr(db,'_command_document',replaced)
    before = db.get(row['job_id']),db.events(row['job_id'])
    try:
        with pytest.raises(StateDirRefused,match='link or junction'):
            request(intent)
    finally:
        # Remove only the temporary junction, then restore the claimed job's path.
        if saved.exists():
            if job.exists(): job.rmdir()
            saved.rename(job)
    assert before == (db.get(row['job_id']),db.events(row['job_id']))


@pytest.mark.parametrize('state',['admitted','uncertain','succeeded'])
def test_non_live_states_do_not_gain_new_intent(intent,state):
    _,db,row,_ = intent
    with dal.connection_scope(db.database) as connection:
        connection.execute('UPDATE jobs SET state=? WHERE job_id=?',(state,row['job_id']))
    before = db.get(row['job_id']),db.events(row['job_id'])
    if state == 'succeeded': assert request(intent) == before[0]
    else:
        with pytest.raises(JobRefused): request(intent)
    assert before == (db.get(row['job_id']),db.events(row['job_id']))


def test_v2_wait_policy_cannot_record_intent(runner_fixture):
    _,_,_,observer,store,*_ = runner_fixture
    db = store(watcher_start_observer=observer(clock=lambda:0.),clock_ms=lambda:1000)
    row = db.admit({})
    with db.claim(row['job_id'],row['nonce'],win32.current_identity()):
        with pytest.raises(JobRefused,match='^WATCHER_GRACEFUL_STOP_REQUIRED$'):
            record_stop_intent(db,row['job_id'],row['nonce'],2,actor='David')
        assert db.get(row['job_id'])['stop_requested_ms'] is None


def test_existing_public_stop_still_refuses_claimed_v3(intent):
    _,db,row,_ = intent
    with pytest.raises(actions.NotStoppable):
        actions.JobActions(db).stop(row['job_id'],row['nonce'],row['state_version'],actor='David')
    assert db.get(row['job_id'])['stop_requested_ms'] is None


def test_concurrent_old_version_requests_accept_once(intent):
    _,db,row,_ = intent; barrier = threading.Barrier(2)
    def stop():
        barrier.wait(timeout=30)
        try: return request(intent)['state_version']
        except JobRefused as error: return str(error)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a,b = pool.submit(stop),pool.submit(stop)
        values = [a.result(timeout=30),b.result(timeout=30)]
    assert sorted(map(str,values)) == ['3','ACTION_FENCED']
    assert sum(e['event']=='operator_stop_requested' for e in db.events(row['job_id'])) == 1
