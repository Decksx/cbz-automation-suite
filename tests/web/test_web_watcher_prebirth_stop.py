"""Real private pre-birth receipts; native launch is a recorder, never a watcher."""
import json
import os
import threading
from contextlib import contextmanager
from types import SimpleNamespace
import pytest
from comic_automation.database import dal
from comic_automation.web.jobs import prebirth_stop as m, win32
from comic_automation.web.state_dir import StateDirRefused
from comic_automation.web.jobs.stop_intent import record_stop_intent
from test_web_watcher_stop_intent import intent, runner_fixture, request  # noqa: F401
from test_web_watcher_v3_integration import admit_v3
from test_web_watcher_start_gates import settle

pytestmark=pytest.mark.skipif(os.name!='nt',reason='Windows private claim/receipt')


def finish(intent,attempted=False):
    _,store,previous,claim=intent
    return m.finish_claimed_stop(store,claim,previous,attempted=attempted)


def test_positive_prebirth_receipt_precedes_terminal_commit(intent):
    state,store,previous,claim=intent
    assert claim._claimed_snapshot==previous
    request(intent)
    assert claim._claimed_snapshot==previous and previous['stop_requested_ms'] is None
    result=finish(intent)
    doc,digest=m.read_claimed_stop_receipt(store,result)
    assert result['state']=='refused' and result['outcome']=='OPERATOR_STOP_BEFORE_TOOL'
    assert doc['version']==2 and doc['kind']=='prebirth_stop'
    assert doc['stop']=={'requested':True,'delivered':False}
    assert all(doc[key] is None for key in ('child','exit_code','job_object_name','logs','descendants'))
    assert doc['state_identity']==list(store.identity)
    events=store.events(claim.job_id)
    assert events[-2]['event']=='stop_before_birth_proven'
    assert events[-1]['event']=='refused_prebirth_stop' and digest in events[-1]['details_json']
    assert not claim._closed


@pytest.mark.parametrize('attempted',[True,None,0])
def test_missing_positive_no_attempt_proof_cannot_publish(intent,attempted):
    state,store,_,claim=intent; request(intent)
    with pytest.raises(m.JobRefused,match='^PREBIRTH_STOP_NO_ATTEMPT_REQUIRED$'): finish(intent,attempted)
    assert store.get(claim.job_id)['state']=='claimed'
    assert not (state.path/'jobs'/claim.job_id/'exit.json').exists()


@pytest.mark.parametrize('field,value',[('child',{}),('stop',{'requested':True,'delivered':True}),
    ('kind','child_exit'),('state_identity',[1,1]),('logs',{})])
def test_prebirth_receipt_cannot_gain_child_delivery_or_false_proof(intent,field,value):
    state,store,_,claim=intent; request(intent); row=finish(intent)
    path=state.path/'jobs'/claim.job_id/'exit.json'
    doc=json.loads(path.read_bytes()); doc[field]=value; path.write_text(m._json(doc),encoding='utf-8')
    with pytest.raises(m.JobRefused,match='^PREBIRTH_STOP_RECEIPT_MISMATCH$'):
        m.read_claimed_stop_receipt(store,row)


def test_partial_file_write_never_commits_terminal_state(intent,monkeypatch):
    state,store,_,claim=intent; request(intent)
    def failed(*args): raise OSError('fsync failed')
    with monkeypatch.context() as patch:
        patch.setattr(m.os,'fsync',failed)
        with pytest.raises(OSError): finish(intent)
    assert store.get(claim.job_id)['state']=='claimed' and not claim._closed
    assert not (state.path/'jobs'/claim.job_id/'exit.json').exists()
    assert (state.path/'jobs'/claim.job_id/'exit.json.tmp').exists()


def test_terminal_commit_failure_preserves_receipt_but_holds_admission(intent,monkeypatch):
    _,store,_,claim=intent; request(intent); event=store._event
    def failed(db,row,name,*args):
        if name=='refused_prebirth_stop': raise OSError('commit failed')
        return event(db,row,name,*args)
    with monkeypatch.context() as patch:
        patch.setattr(store,'_event',failed)
        with pytest.raises(OSError): finish(intent)
    row=store.get(claim.job_id)
    assert row['state']=='claimed' and not claim._closed
    assert m.read_claimed_stop_receipt(store,row)[0]['kind']=='prebirth_stop'


def test_recorded_child_is_refused_before_no_birth_event(intent):
    _,store,previous,claim=intent
    with dal.connection_scope(store.database) as db:
        db.execute('UPDATE jobs SET child_pid=111 WHERE job_id=?',(claim.job_id,))
    previous=dict(previous,child_pid=111)
    record_stop_intent(store,claim.job_id,claim.nonce,previous['state_version'],actor='fixture')
    with pytest.raises(m.JobRefused,match='^PREBIRTH_STOP_CHILD_RECORDED$'):
        m.finish_claimed_stop(store,claim,previous,attempted=False)
    assert all(e['event']!='stop_before_birth_proven' for e in store.events(claim.job_id))


def test_byte_validator_rejects_a_later_recorded_child(intent):
    _,store,_,_=intent; request(intent); row=finish(intent)
    with pytest.raises(m.JobRefused,match='^PREBIRTH_STOP_CHILD_RECORDED$'):
        m.read_claimed_stop_receipt(store,dict(row,child_pid=111))


@pytest.mark.parametrize('stage',['before_proof','before_terminal'])
def test_row_change_never_creates_false_prebirth_transition(intent,monkeypatch,stage):
    _,store,_,claim=intent; request(intent)
    def change():
        with dal.connection_scope(store.database) as db:
            db.execute("UPDATE jobs SET outcome='changed' WHERE job_id=?",(claim.job_id,))
    if stage=='before_proof':
        adopt=m.adopt_stop_intent
        def moved(*args): result=adopt(*args); change(); return result
        monkeypatch.setattr(m,'adopt_stop_intent',moved)
    else:
        read=m.read_claimed_stop_receipt
        def moved(*args): result=read(*args); change(); return result
        monkeypatch.setattr(m,'read_claimed_stop_receipt',moved)
    with pytest.raises(m.JobRefused,match='^PREBIRTH_STOP_FENCED$'): finish(intent)
    assert store.get(claim.job_id)['state']=='claimed'
    events=store.events(claim.job_id)
    assert all(e['event']!='refused_prebirth_stop' for e in events)
    if stage=='before_proof': assert all(e['event']!='stop_before_birth_proven' for e in events)


@pytest.mark.parametrize('times,code',[
    ([1100,1050,1200],'PREBIRTH_STOP_TIME_INVALID'),
    ([1000,1100,1000],'RECEIPT_FROM_FUTURE'),
])
def test_receipt_and_terminal_times_are_fenced(intent,monkeypatch,times,code):
    _,store,_,claim=intent; request(intent); values=iter(times)
    monkeypatch.setattr(store,'clock_ms',lambda:next(values))
    with pytest.raises(m.JobRefused,match='^'+code+'$'): finish(intent)
    assert store.get(claim.job_id)['state']=='claimed'


@pytest.mark.parametrize('fault',['time','details'])
def test_intent_is_checked_before_durable_no_birth_assertion(intent,monkeypatch,fault):
    _,store,_,claim=intent; request(intent); write=store._write
    @contextmanager
    def corrupt(*args,**kwargs):
        with write(*args,**kwargs) as db:
            class Proxy:
                def __getattr__(self,name): return getattr(db,name)
                def execute(self,sql,params=()):
                    cursor=db.execute(sql,params)
                    if 'SELECT at_ms,details_json FROM job_events' not in sql:return cursor
                    rows=[dict(value) for value in cursor.fetchall()]
                    if fault=='time': rows[0]['at_ms']+=1
                    else: rows[0]['details_json']='{}'
                    return SimpleNamespace(fetchall=lambda:rows)
            yield Proxy()
    with monkeypatch.context() as patch:
        patch.setattr(store,'_write',corrupt)
        with pytest.raises(m.JobRefused,match='^PREBIRTH_STOP_INTENT_REQUIRED$'):finish(intent)
    assert all(e['event']!='stop_before_birth_proven' for e in store.events(claim.job_id))


@pytest.mark.parametrize('fault',['missing','actor','time','details','generation','duplicate'])
def test_empty_child_fields_do_not_replace_durable_no_birth_proof(intent,monkeypatch,fault):
    _,store,_,claim=intent; request(intent); row=finish(intent); scope=dal.connection_scope
    @contextmanager
    def corrupt(*args,**kwargs):
        with scope(*args,**kwargs) as db:
            class Proxy:
                def __getattr__(self,name): return getattr(db,name)
                def execute(self,sql,params=()):
                    cursor=db.execute(sql,params)
                    if 'SELECT * FROM job_events' not in sql or 'stop_before_birth_proven' not in sql:
                        return cursor
                    rows=[dict(value) for value in cursor.fetchall()]
                    if fault=='missing': rows=[]
                    elif fault=='actor': rows[0]['actor']='foreign'
                    elif fault=='time': rows[0]['at_ms']=row['stop_requested_ms']-1
                    elif fault=='details': rows[0]['details_json']='{}'
                    elif fault=='generation': rows[0]['state_version']+=1
                    else: rows=rows*2
                    return SimpleNamespace(fetchall=lambda:rows)
            yield Proxy()
    with monkeypatch.context() as patch:
        patch.setattr(dal,'connection_scope',corrupt)
        with pytest.raises(m.JobRefused,match='^PREBIRTH_STOP_PROOF_REQUIRED$'):
            m.read_claimed_stop_receipt(store,row)


@pytest.mark.parametrize('stage',['read','final_gate','unrelated_failure'])
def test_runner_proves_intent_before_any_native_attempt(runner_fixture,monkeypatch,stage):
    state,spec,observer,store,row,start,calls,_=admit_v3(runner_fixture)
    method='check_before_create' if stage=='final_gate' else 'read_command'
    original=getattr(store,method); requested=[]
    def interrupted(claim,version,*args,**kwargs):
        if not requested:
            record_stop_intent(store,claim.job_id,claim.nonce,version,actor='fixture')
            requested.append(True)
        if stage=='unrelated_failure': raise OSError('unrelated startup failure')
        return original(claim,version,*args,**kwargs)
    monkeypatch.setattr(store,method,interrupted)
    owner=start(store,row,observer(clock=lambda:0.),registry=lambda _:spec)
    settle(owner)
    assert not calls and owner.row['state']=='refused' and owner.reason is None
    assert owner.row['outcome']=='OPERATOR_STOP_BEFORE_TOOL' and owner.claim._closed
    doc,_=m.read_claimed_stop_receipt(store,owner.row)
    assert doc['kind']=='prebirth_stop' and doc['stop_evidence']['proof']=='never_attempted'
    assert doc['stop_evidence']['pre_attempt_exception']==('OSError' if stage=='unrelated_failure' else 'JobRefused')


def test_cleanup_stays_owned_before_no_child_receipt(runner_fixture,monkeypatch):
    from comic_automation.web import watcher_stop_launch
    state,spec,observer,store,row,start,calls,releases=admit_v3(runner_fixture)
    entered,release=threading.Event(),threading.Event(); releases.append(release)
    now=[0.]; prepare=watcher_stop_launch.prepare_stop_launch
    def blocked(*args,**kwargs):
        result=prepare(*args,**kwargs)
        current=store.get(row['job_id'])
        record_stop_intent(store,row['job_id'],row['nonce'],current['state_version'],actor='fixture')
        now[0]=1.; entered.set(); assert release.wait(30)
        return result
    monkeypatch.setattr(watcher_stop_launch,'prepare_stop_launch',blocked)
    obs=observer(clock=lambda:now[0],budget=.05)
    boundary,waiting,finishing=threading.Event(),threading.Event(),threading.Event()
    close,wait,finish=obs.close,obs.wait_closed,m.finish_claimed_stop
    def nonblocking_close(timeout=2.): return close(0)
    def owned_wait():
        waiting.set(); boundary.set(); return wait()
    def after_cleanup(*args,**kwargs):
        finishing.set(); boundary.set()
        assert release.is_set() and not obs._thread.is_alive(), 'receipt entered before owned cleanup'
        return finish(*args,**kwargs)
    monkeypatch.setattr(obs,'close',nonblocking_close)
    monkeypatch.setattr(obs,'wait_closed',owned_wait)
    monkeypatch.setattr(m,'finish_claimed_stop',after_cleanup)
    owner=start(store,row,obs,registry=lambda _:spec)
    try:
        assert boundary.wait(30)
        assert waiting.is_set() and not finishing.is_set()
        assert entered.is_set() and owner.io is not None and not owner.claim._closed
        assert store.get(row['job_id'])['state']=='claimed'
        assert not (state.path/'jobs'/row['job_id']/'exit.json').exists() and not calls
    finally: release.set()
    settle(owner)
    assert owner.row['state']=='refused' and owner.claim._closed and not calls


def test_actual_launch_attempt_never_gets_never_attempted_receipt(runner_fixture,monkeypatch):
    state,spec,observer,store,row,start,calls,_=admit_v3(runner_fixture)
    def attempted(*args,**kwargs):
        current=store.get(row['job_id'])
        record_stop_intent(store,row['job_id'],row['nonce'],current['state_version'],actor='fixture')
        calls.append(True)
        raise win32.NativeLaunchError('explicit no child',5,child_created=False)
    monkeypatch.setattr(win32,'launch',attempted)
    owner=start(store,row,observer(clock=lambda:0.),registry=lambda _:spec)
    settle(owner)
    assert calls and owner.row['state']=='uncertain'
    assert not (state.path/'jobs'/row['job_id']/'exit.json').exists()


def test_prebirth_setup_read_failure_holds_uncertain(runner_fixture,monkeypatch):
    _,spec,observer,store,row,start,calls,_=admit_v3(runner_fixture)
    def interrupted(claim,version):
        record_stop_intent(store,claim.job_id,claim.nonce,version,actor='fixture')
        raise OSError('pre-attempt fixture')
    def failed(*args): raise OSError('setup read failed')
    with monkeypatch.context() as patch:
        patch.setattr(store,'read_command',interrupted)
        patch.setattr(store,'get',failed)
        owner=start(store,row,observer(clock=lambda:0.),registry=lambda _:spec)
        assert owner.reason=='PREBIRTH_STOP_SETUP_FAILED'
    settle(owner)
    assert owner.row['state']=='uncertain' and not calls
    assert all(e['event']!='stop_before_birth_proven' for e in store.events(row['job_id']))


@pytest.mark.parametrize('artifact',['exit.json','exit.json.tmp','stop.request','nonce_tmp'])
def test_existing_artifact_refuses_before_durable_proof(intent,artifact):
    state,store,_,claim=intent; request(intent)
    name='stop.request.'+claim.nonce+'.tmp' if artifact=='nonce_tmp' else artifact
    path=state.path/'jobs'/claim.job_id/name
    path.write_bytes(b'preserve existing bytes')
    with pytest.raises(m.JobRefused,match='^PREBIRTH_STOP_ARTIFACT_UNCERTAIN$'): finish(intent)
    assert path.read_bytes()==b'preserve existing bytes'
    assert store.get(claim.job_id)['state']=='claimed'
    assert all(e['event']!='stop_before_birth_proven' for e in store.events(claim.job_id))


@pytest.mark.parametrize('call',[1,2])
def test_both_publication_privacy_checks_are_required(intent,monkeypatch,call):
    state,store,_,claim=intent; request(intent)
    root=state.path/'jobs'/claim.job_id
    original=m.state_dir.check_private; seen=[]
    def checked(home,paths):
        paths=list(paths)
        if paths==[root/'exit.json',root/'exit.json.tmp']:
            seen.append(True)
            if len(seen)==call: raise StateDirRefused('fixture privacy')
        return original(home,paths)
    with monkeypatch.context() as patch:
        patch.setattr(m.state_dir,'check_private',checked)
        with pytest.raises(StateDirRefused,match='fixture privacy'): finish(intent)
    assert len(seen)==call and not (root/'exit.json').exists()
    assert store.get(claim.job_id)['state']=='claimed'
    proof=[e for e in store.events(claim.job_id) if e['event']=='stop_before_birth_proven']
    assert len(proof)==call-1
    assert (root/'exit.json.tmp').exists()==(call==2)


def test_duplicate_no_birth_proof_is_refused_before_append(intent):
    state,store,_,claim=intent; row=request(intent)
    with store._write() as db:
        store._event(db,row,'stop_before_birth_proven',f'runner:{claim.runner.pid}:{claim.runner.created_at}',
                     store._time(db),{'proof':'never_attempted','intent_version':row['state_version'],
                                      'pre_attempt_exception':None})
    with pytest.raises(m.JobRefused,match='^PREBIRTH_STOP_PROOF_EXISTS$'): finish(intent)
    assert len([e for e in store.events(claim.job_id) if e['event']=='stop_before_birth_proven'])==1
    assert not (state.path/'jobs'/claim.job_id/'exit.json').exists()


@pytest.mark.parametrize('fault',['intent_count','intent_time','intent_details','future_version','exception_type'])
def test_validator_directly_checks_intent_and_proof_generation(intent,monkeypatch,fault):
    _,store,_,claim=intent; request(intent); row=finish(intent); scope=dal.connection_scope
    @contextmanager
    def corrupt(*args,**kwargs):
        with scope(*args,**kwargs) as db:
            class Proxy:
                def __getattr__(self,name): return getattr(db,name)
                def execute(self,sql,params=()):
                    cursor=db.execute(sql,params)
                    if 'SELECT * FROM job_events' not in sql:return cursor
                    rows=[dict(value) for value in cursor.fetchall()]
                    is_intent='operator_stop_requested' in sql
                    if is_intent:
                        if fault=='intent_count': rows=rows*2
                        elif fault=='intent_time': rows[0]['at_ms']+=1
                        elif fault=='intent_details': rows[0]['details_json']='{}'
                    if fault=='future_version':
                        rows[0]['state_version']=row['state_version']+1
                        if not is_intent:
                            details=json.loads(rows[0]['details_json'])
                            details['intent_version']=row['state_version']+1
                            rows[0]['details_json']=m._json(details)
                    if fault=='exception_type' and not is_intent:
                        details=json.loads(rows[0]['details_json']); details['pre_attempt_exception']=[]
                        rows[0]['details_json']=m._json(details)
                    return SimpleNamespace(fetchall=lambda:rows)
            yield Proxy()
    code='PREBIRTH_STOP_INTENT_REQUIRED' if fault.startswith('intent_') else 'PREBIRTH_STOP_PROOF_REQUIRED'
    with monkeypatch.context() as patch:
        patch.setattr(dal,'connection_scope',corrupt)
        with pytest.raises(m.JobRefused,match='^'+code+'$'): m._evidence(store,row)


@pytest.mark.parametrize('fault',['v2','classification'])
def test_validator_checks_policy_after_consistent_command_digest(intent,fault):
    state,store,_,claim=intent; request(intent); row=finish(intent)
    path=state.path/'jobs'/claim.job_id/'command.json'
    command=json.loads(path.read_bytes())
    if fault=='v2':
        command['seal']['version']=2
        command['seal'].pop('watcher_stop')
        command['seal']['stop_policy']='wait'
    else: command['kind']='task'
    raw=m._json(command).encode('utf-8'); path.write_bytes(raw)
    with dal.connection_scope(store.database) as db:
        db.execute('UPDATE jobs SET command_digest=?,seal_digest=?,seal_json=?,kind=? WHERE job_id=?',
                   (m._digest(raw),m._digest(m._json(command['seal']).encode('utf-8')),
                    m._json(command['seal']),command['kind'],claim.job_id))
    row=store.get(claim.job_id)
    assert store._command_document(row,raw)==command
    code='PREBIRTH_STOP_POLICY_REQUIRED' if fault=='v2' else 'INVALID_WATCHER_START_REQUEST'
    with pytest.raises(m.JobRefused,match='^'+code+'$'):m._evidence(store,row)


def test_validator_requires_integer_ended_time(intent):
    state,store,_,claim=intent; request(intent); row=finish(intent)
    path=state.path/'jobs'/claim.job_id/'exit.json'
    doc=json.loads(path.read_bytes()); doc['ended_ms']=float(doc['ended_ms'])
    path.write_text(m._json(doc),encoding='utf-8')
    with pytest.raises(m.JobRefused,match='^PREBIRTH_STOP_TIME_INVALID$'):
        m.read_claimed_stop_receipt(store,row)
