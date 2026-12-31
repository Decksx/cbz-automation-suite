"""No-dispatch evidence guards; native-proof isolation is explicit in each case."""
import os
from contextlib import contextmanager
from types import SimpleNamespace
import pytest
from comic_automation.database import dal
from comic_automation.web.jobs import stop_undelivered as m, stop_receipt, receipts
from comic_automation.web.jobs.store import JobRefused, ProcessIdentity
from comic_automation.web.state_dir import StateDirRefused
from test_web_watcher_stop_delivery import delivery, intent, runner_fixture  # noqa: F401

pytestmark=pytest.mark.skipif(os.name!='nt',reason='Windows private runner claim')


def call(delivery,attempted=False):
    store,claim,previous,_=delivery
    return m.record_undelivered_exit(store,claim,previous,object(),object(),attempted=attempted)


@pytest.mark.parametrize('attempted',[True,None,0])
def test_only_positive_no_attempt_memory_is_accepted(delivery,attempted):
    with pytest.raises(JobRefused,match='^STOP_PUBLICATION_OUTCOME_UNKNOWN$'): call(delivery,attempted)


def test_real_native_and_log_proof_is_required(delivery):
    with pytest.raises(JobRefused,match='^RECEIPT_OWNER_MISMATCH$'): call(delivery)
    assert all(e['event']!='operator_stop_not_delivered' for e in delivery[0].events(delivery[1].job_id))


@pytest.fixture
def proof_isolated(delivery,monkeypatch):
    # Only these guard tests stub native finality; the native runner test is real.
    monkeypatch.setattr(m,'_native_log_proof',lambda *args:(0,{}))
    return delivery


def test_records_bound_no_dispatch_evidence_without_row_or_artifact_change(proof_isolated):
    store,claim,_,prepared=proof_isolated; before=store.get(claim.job_id)
    assert call(proof_isolated)==before and store.get(claim.job_id)==before
    evidence=stop_receipt.born_stop_evidence(store,before)
    assert evidence['publication_outcome']=='child_exited_before_dispatch'
    assert evidence['delivery_event_seq'] is None and evidence['signal_sha256'] is None
    assert not prepared.stop_file.exists() and not claim._closed
    with pytest.raises(JobRefused,match='^STOP_PUBLICATION_OUTCOME_CONFLICT$'): call(proof_isolated)


@pytest.mark.parametrize('artifact',['signal','temporary'])
def test_unattributed_artifact_never_becomes_no_delivery(proof_isolated,artifact):
    store,claim,_,prepared=proof_isolated
    path=prepared.stop_file if artifact=='signal' else prepared.stop_file.parent/('stop.request.'+claim.nonce+'.tmp')
    path.write_bytes(b'uncertain')
    with pytest.raises(JobRefused,match='^STOP_UNDELIVERED_ARTIFACT_UNCERTAIN$'): call(proof_isolated)
    assert path.read_bytes()==b'uncertain'
    assert all(e['event']!='operator_stop_not_delivered' for e in store.events(claim.job_id))


def test_row_is_refenced_before_native_proof(proof_isolated,monkeypatch):
    store,claim,_,_=proof_isolated; adopt=m.adopt_stop_intent; checked=[]
    def changed(*args):
        row=adopt(*args)
        with dal.connection_scope(store.database) as db:
            db.execute("UPDATE jobs SET outcome='changed' WHERE job_id=?",(claim.job_id,))
        return row
    monkeypatch.setattr(m,'adopt_stop_intent',changed)
    monkeypatch.setattr(m,'_native_log_proof',lambda *args:checked.append(1))
    with pytest.raises(JobRefused,match='^STOP_UNDELIVERED_FENCED$'): call(proof_isolated)
    assert not checked


@pytest.mark.parametrize('artifact',['signal','temporary'])
def test_new_artifact_invalidates_recorded_no_delivery_proof(proof_isolated,artifact):
    store,claim,_,prepared=proof_isolated; row=call(proof_isolated)
    path=prepared.stop_file if artifact=='signal' else prepared.stop_file.parent/('stop.request.'+claim.nonce+'.tmp')
    path.write_bytes(b'uncertain')
    code='RECEIPT_STOP_UNDELIVERED_ARTIFACT' if artifact=='signal' else 'ORPHAN_STOP_REQUEST_TEMP'
    with pytest.raises(JobRefused,match='^'+code+'$'): stop_receipt.born_stop_evidence(store,row)


def test_row_is_refenced_after_native_proof(proof_isolated,monkeypatch):
    store,claim,_,_=proof_isolated
    def changed(*args):
        with dal.connection_scope(store.database) as db:
            db.execute("UPDATE jobs SET outcome='changed' WHERE job_id=?",(claim.job_id,))
        return 0,{}
    monkeypatch.setattr(m,'_native_log_proof',changed)
    with pytest.raises(JobRefused,match='^STOP_UNDELIVERED_FENCED$'): call(proof_isolated)


@pytest.mark.parametrize('fault',['actor','time','details','duplicate','conflicting_delivery'])
def test_corrupt_no_delivery_event_cannot_prove_a_receipt(proof_isolated,monkeypatch,fault):
    store,claim,_,_=proof_isolated
    row=call(proof_isolated); scope=dal.connection_scope
    @contextmanager
    def corrupt(*args,**kwargs):
        with scope(*args,**kwargs) as db:
            def execute(sql,params=()):
                cursor=db.execute(sql,params)
                if 'SELECT * FROM job_events' not in sql: return cursor
                rows=[dict(value) for value in cursor.fetchall()]
                if 'operator_stop_not_delivered' in sql:
                    if fault=='actor': rows[0]['actor']='foreign'
                    elif fault=='time': rows[0]['at_ms']=row['stop_requested_ms']-1
                    elif fault=='details': rows[0]['details_json']='{}'
                    elif fault=='duplicate': rows=rows*2
                elif 'operator_stop_delivered' in sql and fault=='conflicting_delivery': rows=[{}]
                return SimpleNamespace(fetchall=lambda:rows)
            yield SimpleNamespace(execute=execute)
    with monkeypatch.context() as patch:
        patch.setattr(dal,'connection_scope',corrupt)
        with pytest.raises(JobRefused,match='^RECEIPT_STOP_UNDELIVERED_MISMATCH$'):
            stop_receipt.born_stop_evidence(store,row)


@pytest.mark.parametrize('fault',['missing','time','details'])
def test_intent_event_is_required_before_recording_no_delivery(proof_isolated,monkeypatch,fault):
    """Corrupt only the intent read; delegate writes so bypassing the guard is observable."""
    store,claim,_,_=proof_isolated; scope=dal.connection_scope
    @contextmanager
    def corrupt(*args,**kwargs):
        with scope(*args,**kwargs) as db:
            class Proxy:
                def __getattr__(self,name): return getattr(db,name)
                def execute(self,sql,params=()):
                    cursor=db.execute(sql,params)
                    if 'SELECT at_ms,details_json FROM job_events' not in sql: return cursor
                    rows=[dict(value) for value in cursor.fetchall()]
                    if fault=='missing': rows=[]
                    elif fault=='time': rows[0]['at_ms']+=1
                    else: rows[0]['details_json']='{}'
                    return SimpleNamespace(fetchall=lambda:rows)
            yield Proxy()
    with monkeypatch.context() as patch:
        patch.setattr(dal,'connection_scope',corrupt)
        with pytest.raises(JobRefused,match='^STOP_UNDELIVERED_INTENT_REQUIRED$'): call(proof_isolated)
    assert all(e['event']!='operator_stop_not_delivered' for e in store.events(claim.job_id))


def test_privacy_is_rechecked_after_native_proof_before_the_event(proof_isolated,monkeypatch):
    store,claim,_,_=proof_isolated; check=store._check_job; native_done=[]
    def proof(*args): native_done.append(True); return 0,{}
    def privacy(job_id):
        if native_done: raise StateDirRefused('privacy changed during proof')
        return check(job_id)
    with monkeypatch.context() as patch:
        patch.setattr(m,'_native_log_proof',proof)
        patch.setattr(store,'_check_job',privacy)
        with pytest.raises(StateDirRefused,match='privacy changed during proof'): call(proof_isolated)
    assert native_done and not claim._closed
    assert all(e['event']!='operator_stop_not_delivered' for e in store.events(claim.job_id))


def test_receipt_end_cannot_precede_the_later_no_delivery_record(proof_isolated,monkeypatch):
    store,claim,_,_=proof_isolated
    monkeypatch.setattr(store,'clock_ms',lambda:1100)
    row=call(proof_isolated)
    assert row['stop_requested_ms']==1000
    assert stop_receipt.born_stop_evidence(store,row)['no_delivery_recorded_ms']==1100
    child=ProcessIdentity(row['child_pid'],int(row['child_created_at']),claim.runner.session_id)
    with pytest.raises(JobRefused,match='^EXIT_RECEIPT_PREDATES_STOP$'):
        receipts._bound_document(store,row,claim,SimpleNamespace(identity=child,name=row['job_object_name']),
                                  0,{},1050,'succeeded')
