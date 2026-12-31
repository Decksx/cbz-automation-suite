"""Temporary WAL ledger; no real watcher, native process or production home."""
from dataclasses import FrozenInstanceError
import sqlite3
import threading
import pytest
from comic_automation.database import dal
from comic_automation.web import state_dir
from comic_automation.web.jobs.store import _SCHEMA, HOLDING, JobStore, _json
from comic_automation.web.watcher_candidate import CandidateReader, CandidateRefused

JOB='01MAFJ8NP2540YWYZA123R5ETD'


class FixtureClock:
    """Keep filesystem/SQLite fixture work independent of host scheduling."""
    def __init__(self):
        self.now = 0.

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def ledger(tmp_path,monkeypatch):
    monkeypatch.setattr(state_dir,'check_private',lambda *a:None)
    path=tmp_path/'console.sqlite3';info=tmp_path.stat();identity=(info.st_dev,info.st_ino)
    with dal.connection_scope(path) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE console_meta(key TEXT PRIMARY KEY,value TEXT)')
        db.execute('INSERT INTO console_meta VALUES (?,?)',('state_dir_identity',f'{identity[0]}:{identity[1]}'))
        db.execute(_SCHEMA[0])
        db.execute('''INSERT INTO jobs(job_id,nonce,tool_id,operator,kind,readonly,dry_run,effects_json,
          seal_json,seal_digest,command_digest,state,state_version,admitted_ms,claim_deadline_ms,updated_ms,
          runner_pid,runner_created_at,runner_session_id,child_pid,child_created_at,job_object_name)
          VALUES (?,?, 'watcher','fixture','service',0,0,'["service"]','{}',?,?,'running',3,1,2,3,11,'101',1,12,'102',?)''',
          (JOB,'a'*32,'b'*64,'c'*64,'Local\\cbz-console-'+JOB))
    reader=CandidateReader(tmp_path,identity,clock=FixtureClock())
    def change(sql,args=()):
        with dal.connection_scope(path) as db:db.execute(sql,args)
    return reader,change,path


def read(reader):return reader.read(reader.clock()+5,threading.Event())


def test_fixture_io_spends_no_budget_until_clock_is_advanced(ledger):
    reader,_,_=ledger
    # Pin the shared fixture's clock contract, including the generation reread.
    assert reader.clock()==0
    candidate=reader.read(5,threading.Event())
    assert reader.unchanged(candidate,5,threading.Event())
    assert reader.clock()==0
    reader.clock.advance(6)
    with pytest.raises(CandidateRefused,match='candidate_timeout'):
        reader.read(5,threading.Event())


def test_snapshot_is_immutable_and_same_generation_can_be_rechecked(ledger):
    reader,_,_=ledger;candidate=read(reader)
    assert candidate.job_id==JOB and candidate.runner.pid==11 and candidate.child.pid==12
    assert reader.unchanged(candidate,reader.clock()+5,threading.Event())
    with pytest.raises(FrozenInstanceError):candidate.nonce='foreign'
    assert not reader.unchanged({},reader.clock()+5,threading.Event())


@pytest.mark.parametrize('column,value', [('nonce','d'*32),('state_version',4),('state','uncertain'),
    ('command_digest','d'*64),('seal_digest','e'*64),('runner_pid',13),('child_pid',14),
    ('runner_created_at','103'),('child_created_at','104'),('runner_session_id',2)])
def test_generation_or_identity_change_cannot_match(ledger,column,value):
    reader,change,_=ledger;candidate=read(reader)
    change(f'UPDATE jobs SET {column}=?',(value,))
    assert not reader.unchanged(candidate,reader.clock()+5,threading.Event())


@pytest.mark.parametrize('column,value', [('nonce','x'),('nonce','a'*100000),('seal_digest','b'*100000),
    ('command_digest','X'*64),('state_version',0),('runner_pid',None),('child_pid',None),
    ('runner_created_at','0101'),('child_created_at',None),('runner_session_id',-1),
    ('job_object_name','Local\\foreign'),('readonly',1),('dry_run',1),('effects_json','[]'),('kind','task')],
    ids=[f'bad{i}' for i in range(15)])
def test_invalid_or_incomplete_holding_row_is_not_absence(ledger,column,value):
    reader,change,_=ledger;change(f'UPDATE jobs SET {column}=?',(value,))
    with pytest.raises(CandidateRefused):read(reader)


def test_only_absence_of_holding_watcher_is_empty(ledger):
    reader,change,_=ledger
    change("UPDATE jobs SET state='succeeded'");assert read(reader) is None
    change("UPDATE jobs SET state='running',tool_id='maintenance'");assert read(reader) is None


def test_two_holding_candidates_refuse_even_if_one_is_incomplete(ledger):
    reader,change,_=ledger
    change("INSERT INTO jobs SELECT NULL,?,nonce,tool_id,operator,kind,readonly,dry_run,effects_json,seal_json,seal_digest,command_digest,'admitted',1,admitted_ms,claim_deadline_ms,updated_ms,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL FROM jobs",('01MAFJ8NP2540YWYZA123R5ETE',))
    with pytest.raises(CandidateRefused,match='candidate_ambiguous'):read(reader)


def test_pin_home_and_privacy_are_rechecked(ledger,monkeypatch):
    reader,change,_=ledger
    change("UPDATE console_meta SET value='foreign'")
    with pytest.raises(CandidateRefused,match='candidate_home_changed'):read(reader)
    monkeypatch.setattr(state_dir,'check_private',lambda *a:(_ for _ in ()).throw(state_dir.StateDirRefused('private')))
    with pytest.raises(CandidateRefused,match='candidate_unavailable'):read(reader)


def test_late_result_and_cancellation_refuse(ledger,monkeypatch):
    reader,_,_=ledger;clock=reader.clock;home=reader._home
    def late():
        result=home();clock.advance(6);return result
    monkeypatch.setattr(reader,'_home',late)
    with pytest.raises(CandidateRefused,match='candidate_timeout'):reader.read(5,threading.Event())
    cancelled=threading.Event();cancelled.set()
    with pytest.raises(CandidateRefused,match='candidate_timeout'):reader.read(7,cancelled)


def test_no_admission_lock_mutation_or_history_listing(ledger,monkeypatch):
    reader,_,_=ledger
    def forbidden(*a,**k):pytest.fail('reader touched admission/history')
    monkeypatch.setattr(JobStore,'_home',forbidden)
    monkeypatch.setattr(state_dir,'_try_lock',forbidden)
    monkeypatch.setattr(type(reader.home),'iterdir',forbidden)
    assert read(reader).job_id==JOB


def test_connection_is_read_only_and_closed(ledger,monkeypatch):
    reader,_,_=ledger;original=dal.open_connection;connections=[]
    def opened(*a,**kw):
        assert kw['readonly'] is True and kw['policy'].timeout_seconds==.05
        db=original(*a,**kw);connections.append(db);assert dal.is_readonly(db)
        with pytest.raises(sqlite3.OperationalError):db.execute('DELETE FROM jobs')
        return db
    monkeypatch.setattr(dal,'open_connection',opened)
    assert read(reader)
    with pytest.raises(sqlite3.ProgrammingError):connections[0].execute('SELECT 1')


def test_database_replacement_or_home_identity_change_refuses(ledger,monkeypatch):
    reader,_,_=ledger;home=reader._home;calls=[]
    def replaced():
        value=home();calls.append(1)
        return value if len(calls)==1 else (value[0],value[1]+1)
    monkeypatch.setattr(reader,'_home',replaced)
    with pytest.raises(CandidateRefused,match='candidate_home_changed'):read(reader)
    reader.identity=(1,2)
    with pytest.raises(CandidateRefused,match='candidate_home_changed'):read(reader)


def test_final_deadline_discards_an_already_read_candidate(ledger,monkeypatch):
    reader,_,_=ledger;clock=reader.clock;home=reader._home;calls=[]
    def late():
        result=home();calls.append(1)
        if len(calls)==2:clock.advance(6)
        return result
    monkeypatch.setattr(reader,'_home',late)
    with pytest.raises(CandidateRefused,match='candidate_timeout'):reader.read(5,threading.Event())


def test_missing_database_is_never_created_as_an_empty_ledger(ledger):
    reader,_,path=ledger;path.unlink()
    with pytest.raises(CandidateRefused,match='candidate_unavailable'):read(reader)
    assert not path.exists()


@pytest.mark.parametrize('state',HOLDING)
def test_every_holding_state_remains_a_candidate(ledger,state):
    reader,change,_=ledger;change('UPDATE jobs SET state=?',(state,))
    candidate=read(reader)
    assert candidate is not None and candidate.state==state and candidate.job_id==JOB


def test_over_budget_deadline_refuses_before_io(ledger,monkeypatch):
    reader,_,_=ledger
    monkeypatch.setattr(reader,'_home',lambda:pytest.fail('over-budget request touched the home'))
    with pytest.raises(CandidateRefused,match='candidate_timeout'):
        reader.read(5.001,threading.Event())


@pytest.mark.parametrize('column,value',[
    ('job_id',JOB),('nonce','a'*32),('seal_digest','b'*64),('command_digest','c'*64),
    ('runner_created_at','101'),('child_created_at','102'),
    ('job_object_name','Local\\cbz-console-'+JOB),('effects_json','["service"]')])
def test_nul_suffix_never_hides_a_generation_change(ledger,column,value):
    reader,change,_=ledger;candidate=read(reader)
    change(f'UPDATE jobs SET {column}=?',(value+'\0changed',))
    with pytest.raises(CandidateRefused):
        reader.unchanged(candidate,reader.clock()+5,threading.Event())


def test_nul_pin_and_invalid_utf8_refuse(ledger):
    reader,change,_=ledger
    change('UPDATE console_meta SET value=?',(f'{reader.identity[0]}:{reader.identity[1]}\0changed',))
    with pytest.raises(CandidateRefused):read(reader)
    change('UPDATE console_meta SET value=?',(f'{reader.identity[0]}:{reader.identity[1]}',))
    change('UPDATE jobs SET nonce=?',(b'\xff',))
    with pytest.raises(CandidateRefused):read(reader)


def test_progress_handler_interrupts_the_sql_vm(ledger,monkeypatch):
    reader,_,path=ledger;cancelled=threading.Event();errors=[];interrupts=[]
    with dal.connection_scope(path) as db:
        row=dict(db.execute('SELECT * FROM jobs').fetchone());columns=tuple(row)
        values=[]
        for i in range(2000):
            item=dict(row,admission_seq=None,job_id=f'non-watcher-{i}',tool_id='maintenance')
            values.append(tuple(item[k] for k in columns))
        db.executemany('INSERT INTO jobs VALUES ('+','.join('?' for _ in columns)+')',values)
    original=dal.open_connection
    class Cursor:
        def __init__(self,cursor):self.cursor=cursor
        def fetchone(self):return self.cursor.fetchone()
        def fetchall(self):
            try:return self.cursor.fetchall()
            except sqlite3.OperationalError as exc:
                errors.append(str(exc));raise
    class Tracked:
        def __init__(self,db):self.db=db
        def execute(self,*args):
            try:return Cursor(self.db.execute(*args))
            except sqlite3.OperationalError as exc:
                errors.append(str(exc));raise
        def set_progress_handler(self,callback,steps):
            def progress():
                result=callback();interrupts.append(result);return result
            self.db.set_progress_handler(progress,steps)
        def close(self):self.db.close()
    def opened(*args,**kwargs):
        db=original(*args,**kwargs)
        # Cancel from an executing SQL function, not before read() starts.
        def bounded(value,start,size):
            cancelled.set()
            return None if value is None else value[start-1:start-1+size]
        db.create_function('substr',3,bounded)
        return Tracked(db)
    monkeypatch.setattr(dal,'open_connection',opened)
    with pytest.raises(CandidateRefused,match='candidate_unavailable'):
        reader.read(reader.clock()+5,cancelled)
    assert errors==['interrupted'] and 1 in interrupts


def test_effects_match_the_stores_canonical_serialization(ledger):
    reader,change,_=ledger
    # JobStore.admit writes _json(list(request.effects)), not arbitrary JSON.
    encoded=_json(['service'])
    assert encoded=='["service"]'
    change('UPDATE jobs SET effects_json=?',(encoded,))
    assert read(reader).job_id==JOB


@pytest.mark.parametrize('value',[
    pytest.param('["service"]'.ljust(32)+'\0changed',id='nul-after-slice'),
    pytest.param('["service"]'.ljust(32)+'malformed',id='junk-after-slice'),
    pytest.param('["service"]'.ljust(32)+'["other"]',id='json-after-slice'),
    pytest.param('["service"]'+' '*1000,id='oversized-whitespace'),
    pytest.param(' ["service"]',id='noncanonical-leading-space')])
def test_noncanonical_effects_cannot_hide_a_changed_generation(ledger,value):
    reader,change,_=ledger;candidate=read(reader)
    change('UPDATE jobs SET effects_json=?',(value,))
    with pytest.raises(CandidateRefused):
        reader.unchanged(candidate,reader.clock()+5,threading.Event())
