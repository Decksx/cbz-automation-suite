"""Stop receipt provenance over real private signals; no native proof is fabricated."""
from contextlib import contextmanager
from types import SimpleNamespace
import json
import os
import pytest
from comic_automation.web.jobs import stop_receipt as m, receipts
from comic_automation.web.jobs.stop_delivery import deliver_stop_intent
from comic_automation.web.jobs.store import JobRefused, ProcessIdentity, _json, _digest
from test_web_watcher_stop_delivery import delivery, intent, runner_fixture  # noqa: F401

pytestmark=pytest.mark.skipif(os.name!='nt',reason='Windows private signal')


@pytest.fixture
def proven(delivery):
    store,claim,_,prepared=delivery
    deliver_stop_intent(*delivery)
    return store,claim,store.get(claim.job_id),prepared


def test_real_published_signal_yields_bound_provenance(proven):
    store,claim,row,_=proven
    evidence=m.born_stop_evidence(store,row)
    assert evidence['intent_version']==row['state_version']
    assert evidence['requested_ms']==evidence['delivered_ms']==row['stop_requested_ms']
    assert evidence['delivery_event_seq']==store.events(claim.job_id)[-1]['event_seq']


@pytest.mark.parametrize('fault',[
    'intent_count','intent_duplicate','intent_time','intent_version','intent_details',
    'delivery_count','delivery_duplicate','delivery_hash','delivery_actor','delivery_time',
])
def test_corrupt_event_evidence_is_refused_without_editing_history(proven,monkeypatch,fault):
    """Fault-inject a readonly query result; durable append-only events stay intact."""
    store,_,row,_=proven; scope=m.dal.connection_scope
    @contextmanager
    def corrupt(*args,**kwargs):
        with scope(*args,**kwargs) as db:
            def execute(sql,parameters=()):
                cursor=db.execute(sql,parameters)
                if 'operator_stop_not_delivered' in sql: return cursor
                if 'SELECT * FROM job_events' not in sql: return cursor
                rows=[dict(value) for value in cursor.fetchall()]
                target='intent' if 'operator_stop_requested' in sql else 'delivery'
                if fault.startswith(target):
                    if fault.endswith('count'): rows=[]
                    elif fault.endswith('duplicate'): rows=rows*2
                    elif fault=='intent_time': rows[0]['at_ms']+=1
                    elif fault=='intent_version': rows[0]['state_version']=row['state_version']+1
                    elif fault=='intent_details': rows[0]['details_json']='{}'
                    elif fault=='delivery_hash': rows[0]['details_json']='{}'
                    elif fault=='delivery_actor': rows[0]['actor']='somebody else'
                    elif fault=='delivery_time': rows[0]['at_ms']=row['stop_requested_ms']-1
                return SimpleNamespace(fetchall=lambda:rows)
            yield SimpleNamespace(execute=execute)
    monkeypatch.setattr(m.dal,'connection_scope',corrupt)
    code='RECEIPT_STOP_INTENT_MISMATCH' if fault.startswith('intent') else 'RECEIPT_STOP_DELIVERY_MISMATCH'
    with pytest.raises(JobRefused,match='^'+code+'$'):
        m.born_stop_evidence(store,row)


@pytest.mark.parametrize('artifact',['signal','temporary'])
def test_unexplained_artifact_never_proves_delivery(proven,artifact):
    store,claim,row,prepared=proven
    if artifact=='signal': prepared.stop_file.write_bytes(b'changed')
    else: (prepared.stop_file.parent/('stop.request.'+claim.nonce+'.tmp')).write_bytes(b'orphan')
    code='RECEIPT_STOP_SIGNAL_MISMATCH' if artifact=='signal' else 'ORPHAN_STOP_REQUEST_TEMP'
    with pytest.raises(JobRefused,match='^'+code+'$'): m.born_stop_evidence(store,row)


def test_receipt_end_cannot_precede_delivery(proven):
    store,claim,row,_=proven
    child=ProcessIdentity(row['child_pid'],int(row['child_created_at']),claim.runner.session_id)
    with pytest.raises(JobRefused,match='^EXIT_RECEIPT_PREDATES_STOP$'):
        receipts._bound_document(store,row,claim,SimpleNamespace(identity=child,name=row['job_object_name']),
                                  0,{},row['stop_requested_ms']-1,'succeeded')


def test_file_without_delivery_event_stays_uncertain(delivery):
    store,_,_,prepared=delivery
    prepared.stop_file.write_bytes(b'external')
    row=store.get(delivery[1].job_id)
    with pytest.raises(JobRefused,match='^RECEIPT_STOP_DELIVERY_MISMATCH$'):
        m.born_stop_evidence(store,row)


def test_command_digest_is_checked_inside_stop_evidence(proven):
    store,_,row,prepared=proven
    path=prepared.stop_file.parent/'command.json'
    path.write_bytes(path.read_bytes()+b' ')  # same parsed JSON, changed immutable bytes
    with pytest.raises(JobRefused,match='^COMMAND_DIGEST_CHANGED$'):
        m.born_stop_evidence(store,row)


@pytest.mark.parametrize('change',['classification','policy'])
def test_digest_consistent_bad_v3_policy_refuses_before_event_reads(proven,monkeypatch,change):
    """The policy guard must run before later signal/event mismatches can hide it."""
    store,_,row,prepared=proven
    path=prepared.stop_file.parent/'command.json'; command=json.loads(path.read_bytes())
    if change=='classification': command['kind']='task'
    else: command['seal']['stop_policy']='wait'
    raw=_json(command).encode('utf-8'); path.write_bytes(raw)
    with m.dal.connection_scope(store.database) as db:
        db.execute('UPDATE jobs SET kind=?,seal_json=?,command_digest=?,seal_digest=? WHERE job_id=?',
            (command['kind'],_json(command['seal']),_digest(raw),
             _digest(_json(command['seal']).encode('utf-8')),row['job_id']))
    current=store.get(row['job_id'])
    assert store._command_document(current,raw)==command
    def forbidden(*args,**kwargs): raise AssertionError('bad policy reached event query')
    with monkeypatch.context() as patch:
        patch.setattr(m.dal,'connection_scope',forbidden)
        with pytest.raises(JobRefused,match='^INVALID_WATCHER_START_REQUEST$'):
            m.born_stop_evidence(store,current)
