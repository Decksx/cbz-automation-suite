"""Read-only adoption with a real temporary claim; no watcher or signal launch."""
from dataclasses import replace
from types import SimpleNamespace
import os
import json
import pytest
from comic_automation.database import dal
from comic_automation.web.jobs.stop_adoption import adopt_stop_intent
from comic_automation.web.jobs.stop_intent import record_stop_intent
from comic_automation.web.jobs.store import JobRefused, _digest, _json
from comic_automation.web.state_dir import StateDirRefused
from test_web_watcher_stop_intent import intent, runner_fixture, request  # noqa: F401

pytestmark = pytest.mark.skipif(os.name != 'nt',reason='Windows private ledger/claim')


@pytest.mark.parametrize('state',['claimed','running'])
def test_adopts_only_the_intent_version_without_writing_or_releasing(intent,state):
    home,db,previous,claim = intent
    if state == 'running':
        previous = db.mark_running(claim,2,replace(claim.runner,pid=claim.runner.pid+1))
    accepted = request(intent,previous)
    events = db.events(previous['job_id'])
    assert adopt_stop_intent(db,claim,previous) == accepted
    assert db.get(previous['job_id']) == accepted and db.events(previous['job_id']) == events
    assert not claim._closed
    assert not (home.path/'jobs'/previous['job_id']/'stop.request').exists()


@pytest.mark.parametrize('field,value',[
    ('state_version',4),('state','uncertain'),('nonce','b'*32),
    ('runner_created_at','1'),('runner_pid',1),('runner_session_id',999),
    ('stop_requested_ms',None),('stop_requested_ms',999),('updated_ms',1001),
    ('outcome','unexpected'),('child_pid',111),('command_digest','0'*64),
])
def test_arbitrary_generation_identity_or_row_change_is_not_adopted(intent,field,value):
    _,db,previous,claim = intent
    request(intent)
    with dal.connection_scope(db.database) as connection:
        connection.execute(f'UPDATE jobs SET {field}=? WHERE job_id=?',(value,previous['job_id']))
    before = db.get(previous['job_id']),db.events(previous['job_id'])
    with pytest.raises(JobRefused): adopt_stop_intent(db,claim,previous)
    assert before == (db.get(previous['job_id']),db.events(previous['job_id']))


def test_no_intent_is_not_an_adoptable_version(intent):
    _,db,previous,claim = intent
    with pytest.raises(JobRefused,match='^CLAIM_TRANSITION_FENCED$'):
        adopt_stop_intent(db,claim,previous)


def test_intent_timestamp_cannot_move_backwards_even_with_matching_updated_time(intent):
    _,db,previous,claim = intent
    request(intent)
    with dal.connection_scope(db.database) as connection:
        connection.execute('UPDATE jobs SET stop_requested_ms=999,updated_ms=999 WHERE job_id=?',
                           (previous['job_id'],))
    with pytest.raises(JobRefused,match='^STOP_ADOPTION_FENCED$'):
        adopt_stop_intent(db,claim,previous)


def test_already_adopted_snapshot_cannot_adopt_another_generation(intent):
    _,db,_,claim = intent
    accepted = request(intent)
    with pytest.raises(JobRefused,match='^STOP_ADOPTION_FENCED$'):
        adopt_stop_intent(db,claim,accepted)


def test_closed_claim_cannot_adopt(intent):
    _,db,previous,claim = intent
    request(intent); claim.close()
    with pytest.raises(JobRefused,match='^LIVE_MATCHING_CLAIM_REQUIRED$'):
        adopt_stop_intent(db,claim,previous)


def test_duck_typed_claim_is_refused_before_opening_the_home(intent,monkeypatch):
    """The input guard must run before filesystem I/O, not just the later DB fence."""
    _,db,previous,claim = intent
    request(intent)
    copied = SimpleNamespace(**vars(claim))
    def unexpected(*args,**kwargs):
        raise AssertionError('duck-typed claim reached home inspection')
    with monkeypatch.context() as patch:
        patch.setattr(db,'_home',unexpected)
        with pytest.raises(JobRefused,match='^LIVE_MATCHING_CLAIM_REQUIRED$'):
            adopt_stop_intent(db,copied,previous)


def test_command_bytes_must_still_match_the_intent(intent):
    home,db,previous,claim = intent
    request(intent)
    path = home.path/'jobs'/previous['job_id']/'command.json'
    path.write_bytes(path.read_bytes()+b' ')
    with pytest.raises(JobRefused,match='^COMMAND_DIGEST_CHANGED$'):
        adopt_stop_intent(db,claim,previous)


def test_final_row_is_refenced_after_command_validation(intent,monkeypatch):
    _,db,previous,claim = intent
    request(intent); original = db._command_document
    def moved(*args):
        command = original(*args)
        with dal.connection_scope(db.database) as connection:
            connection.execute("UPDATE jobs SET outcome='moved' WHERE job_id=?",(previous['job_id'],))
        return command
    monkeypatch.setattr(db,'_command_document',moved)
    with pytest.raises(JobRefused,match='^STOP_ADOPTION_FENCED$'):
        adopt_stop_intent(db,claim,previous)


@pytest.mark.parametrize('change',['v2','classification','policy'])
def test_digest_consistent_snapshot_needs_v3_graceful_watcher_policy(intent,change):
    """Even a fully consistent snapshot is not permission to adopt a wait-only task."""
    home,db,previous,claim = intent
    request(intent)
    path = home.path/'jobs'/previous['job_id']/'command.json'
    command = json.loads(path.read_bytes())
    if change == 'classification': command['kind'] = 'task'
    elif change == 'policy': command['seal']['stop_policy'] = 'wait'
    else:
        command['seal']['version'] = 2
        command['seal'].pop('watcher_stop')
        command['seal']['stop_policy'] = 'wait'
    raw = _json(command).encode('utf-8'); path.write_bytes(raw)
    fields = dict(kind=command['kind'],seal_json=_json(command['seal']),
                  command_digest=_digest(raw),seal_digest=_digest(_json(command['seal']).encode('utf-8')))
    with dal.connection_scope(db.database) as connection:
        connection.execute('UPDATE jobs SET kind=?,seal_json=?,command_digest=?,seal_digest=? WHERE job_id=?',
                           (*fields.values(),previous['job_id']))
    previous = dict(previous,**fields)
    assert db._command_document(db.get(previous['job_id']),raw) == command
    code = 'WATCHER_GRACEFUL_STOP_REQUIRED' if change == 'v2' else 'INVALID_WATCHER_START_REQUEST'
    with pytest.raises(JobRefused,match='^'+code+'$'):
        adopt_stop_intent(db,claim,previous)


def test_privacy_is_rechecked_after_command_read(intent,monkeypatch):
    _,db,previous,claim = intent
    request(intent); original = db._check_job; checked = []
    def check(job_id):
        checked.append(job_id)
        if len(checked) == 2: raise StateDirRefused('privacy changed after command read')
        return original(job_id)
    monkeypatch.setattr(db,'_check_job',check)
    try:
        with pytest.raises(StateDirRefused,match='privacy changed'):
            adopt_stop_intent(db,claim,previous)
        assert len(checked) == 2
    finally:
        monkeypatch.setattr(db,'_check_job',original)


@pytest.mark.parametrize('field,value',[
    ('state_version',True),('state_version',0),('state_version',2**63-1),
    ('state','admitted'),('updated_ms','1000'),
])
def test_invalid_previous_snapshot_is_refused(intent,field,value):
    _,db,previous,claim = intent
    request(intent); previous = dict(previous); previous[field] = value
    with pytest.raises(JobRefused,match='^STOP_ADOPTION_FENCED$'):
        adopt_stop_intent(db,claim,previous)
