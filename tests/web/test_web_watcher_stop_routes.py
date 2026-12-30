"""Graceful Stop through real HTTP dispatch, supervisor and temporary ledger."""
import os
import pytest
from comic_automation.web.jobs.supervisor import Supervisor
from comic_automation.web.jobs import win32
from test_web_watcher_stop_intent import intent, runner_fixture  # noqa: F401
from web_support import call, login, make_app, post_headers

pytestmark=pytest.mark.skipif(os.name!='nt',reason='Windows private ledger')
PATH='/api/watcher/stop'


@pytest.fixture
def endpoint(intent,tmp_path):
    state,store,row,claim=intent
    app=make_app(tmp_path)
    service=Supervisor(state); service.store=store
    app.jobs=service
    auth,csrf=login(app)
    body={key:row[key] for key in ('job_id','nonce','state_version')}
    try:yield app,store,claim,auth,csrf,body
    finally:service.close()


def post(endpoint,body=None,path=PATH):
    app,_,_,auth,csrf,default=endpoint
    return call(app,'POST',path,headers=post_headers(auth,csrf),body=default if body is None else body)


@pytest.mark.parametrize('running',[False,True])
def test_http_records_one_intent_and_job_get_shows_stopping(endpoint,running):
    app,store,claim,auth,_,body=endpoint
    if running:
        row=store.mark_running(claim,body['state_version'],win32.current_identity())
        body['state_version']=row['state_version']
    reply=post(endpoint)
    assert reply.status==200
    job=reply.json['job']
    assert job['state']==('running' if running else 'claimed')
    assert job['stop_requested_ms']==1000 and job['state_version']==body['state_version']+1
    assert call(app,'GET','/api/jobs/'+body['job_id'],headers=auth).json['job']==job
    assert not (store.path/'jobs'/body['job_id']/'stop.request').exists()
    events=store.events(body['job_id'])
    assert events[-1]['event']=='operator_stop_requested' and events[-1]['actor']!='fixture'
    assert post(endpoint).status==409 and post(endpoint).json['error']=='STALE'
    assert post(endpoint,dict(body,state_version=job['state_version'])).json['job']==job
    assert store.events(body['job_id'])==events


@pytest.mark.parametrize('change',['query','missing','extra','nonobject'])
def test_bad_envelopes_do_not_record_intent(endpoint,change):
    _,store,_,_,_,body=endpoint
    old=store.get(body['job_id']); path=PATH; payload=dict(body)
    if change=='query':path+='?force=true'
    elif change=='missing':payload.pop('nonce')
    elif change=='extra':payload['pid']=123
    else:payload=[]
    assert post(endpoint,payload,path).status==400
    assert store.get(body['job_id'])==old


def test_get_cannot_stop_and_missing_session_never_records(endpoint):
    app,store,_,auth,csrf,body=endpoint
    assert call(app,'GET',PATH,headers=auth).status==405
    assert call(app,'POST',PATH,body=body).status==401
    assert store.get(body['job_id'])['stop_requested_ms'] is None


def test_v2_watcher_refuses_without_intent(runner_fixture,tmp_path):
    state,spec,request,observer,make_store,*_=runner_fixture
    store=make_store(watcher_start_observer=observer(clock=lambda:0.))
    row=store.admit({}); claim=store.claim(row['job_id'],row['nonce'],win32.current_identity())
    service=Supervisor(state); service.store=store
    app=make_app(tmp_path); app.jobs=service; auth,csrf=login(app)
    try:
        row=store.get(row['job_id'])
        reply=call(app,'POST',PATH,headers=post_headers(auth,csrf),
                   body={key:row[key] for key in ('job_id','nonce','state_version')})
        assert reply.status==409 and reply.json['error']=='WATCHER_GRACEFUL_STOP_REQUIRED'
        assert store.get(row['job_id'])['stop_requested_ms'] is None
    finally:claim.close(); service.close()
