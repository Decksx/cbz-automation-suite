"""Exact native membership: denied/changed evidence and contained fixtures only."""
import ctypes as C
from ctypes import wintypes as W
from dataclasses import replace
import os
from pathlib import Path
import secrets
import sys
from types import SimpleNamespace
import pytest
from comic_automation.web.jobs import win32 as w
from comic_automation.web.jobs.store import ProcessIdentity, JobRefused

pytestmark=pytest.mark.skipif(os.name!='nt',reason='Windows native job membership')
JOB='01MAFJ8NP2540YWYZA123R5ETD'
EXPECTED=ProcessIdentity(123,456,1)


@pytest.fixture
def api(monkeypatch):
    calls=[];options=dict(actual=EXPECTED,session=1,wait=[258,258],member=True,
        process=101,job=201,member_ok=True,close_fail=None)
    def opened(rights,inherit,pid):
        calls.append(('process',rights,inherit,pid));return options['process']
    def job(rights,inherit,name):
        calls.append(('job',rights,inherit,name));return options['job']
    def member(process,job,result):
        calls.append(('member',process,job))
        C.cast(result,C.POINTER(W.BOOL))[0]=options['member']
        return options['member_ok']
    def closed(handle):
        calls.append(('close',handle));return handle!=options['close_fail']
    def identity(handle):
        calls.append(('identity',handle))
        return options['actual'] if not isinstance(options['actual'],list) else options['actual'].pop(0)
    def wait(handle,timeout):
        calls.append(('wait',handle,timeout));return options['wait'].pop(0)
    monkeypatch.setattr(w,'_kernel',SimpleNamespace(OpenProcess=opened,OpenJobObjectW=job,
        IsProcessInJob=member,CloseHandle=closed,WaitForSingleObject=wait))
    monkeypatch.setattr(w,'_identity',identity)
    monkeypatch.setattr(w,'_session',lambda pid:options['session'])
    C.set_last_error(5)
    return options,calls


def test_exact_query_rights_named_job_and_both_handles_closed(api):
    _,calls=api;result=w.observe_membership(JOB,EXPECTED)
    assert result.state=='member' and result.identity==EXPECTED
    assert ('process',0x101000,False,123) in calls
    assert ('job',4,False,'Local\\cbz-console-'+JOB) in calls
    assert ('member',101,201) in calls and calls[-2:]==[('close',201),('close',101)]
    assert len([x for x in calls if x[0]=='wait'])==2


@pytest.mark.parametrize('key,value,state',[
    ('session',2,'unknown'),('actual',replace(EXPECTED,created_at=999),'gone'),
    ('actual',replace(EXPECTED,session_id=2),'unknown'),('actual',replace(EXPECTED,pid=124),'unknown'),
    ('process',0,'unknown'),('job',0,'unknown'),('member',False,'not_member'),
    ('member_ok',False,'unknown'),('wait',[0],'gone'),('wait',[0xffffffff],'unknown'),
    ('wait',[258,0],'gone'),('wait',[258,0xffffffff],'unknown'),
    ('actual',[EXPECTED,replace(EXPECTED,created_at=999)],'unknown'),
    ('close_fail',201,'unknown'),('close_fail',101,'unknown')])
def test_unprovable_observation_never_yields_membership(api,key,value,state):
    options,calls=api;options[key]=value
    assert w.observe_membership(JOB,EXPECTED).state==state
    if options['session']==2:assert not calls
    if any(x[0]=='job' for x in calls) and options['job']:
        assert ('close',201) in calls
    if any(x[0]=='process' for x in calls) and options['process']:
        assert ('close',101) in calls


def test_null_job_never_reaches_any_job_membership_query(api):
    options,calls=api;options['job']=0
    assert w.observe_membership(JOB,EXPECTED).state=='unknown'
    assert not any(x[0]=='member' for x in calls)


def test_bad_identity_or_job_name_refuses_before_open(api):
    _,calls=api
    with pytest.raises(JobRefused):w.observe_membership('../foreign',EXPECTED)
    with pytest.raises(JobRefused):w.observe_membership(JOB,replace(EXPECTED,pid=0))
    assert not calls


def test_real_exact_child_and_foreign_child_in_two_contained_jobs(tmp_path):
    def ident():return '0000000000'+''.join(secrets.choice('0123456789ABCDEFGHJKMNPQRSTVWXYZ') for _ in range(16))
    first,second=ident(),ident()
    def spawn(job):
        return w.launch(job,Path(sys.executable),('-c','import time;time.sleep(30)'),
                        cwd=tmp_path,environment=dict(os.environ))
    with spawn(first) as a, spawn(second) as b:
        assert w.observe_membership(first,a.identity).state=='member'
        assert w.observe_membership(second,b.identity).state=='member'
        # A positive process count in the first job cannot attribute this PID.
        assert a.active_processes()>0
        assert w.observe_membership(first,b.identity).state=='not_member'
        assert w.observe_membership(first,w.current_identity()).state=='not_member'
        assert w.observe_membership(first,replace(a.identity,created_at=a.identity.created_at+1)).state=='gone'
        assert a.wait_root(0) is None and b.wait_root(0) is None
