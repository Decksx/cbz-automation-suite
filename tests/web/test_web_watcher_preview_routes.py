"""Preview security gates and bounded output; temporary roots for native case."""
import json
import os
from types import SimpleNamespace
import pytest
from comic_automation.web.launch_registry import LaunchRegistry, ParamRefused
from comic_automation.web.watcher_observer import FreshObservationRefused
from test_web_watcher_registry_construction import fixture as registry_fixture  # noqa: F401
from web_support import call, login, make_app, post_headers

PATH='/api/tools/watcher/preview'


@pytest.fixture
def endpoint(tmp_path):
    app=make_app(tmp_path); registry=LaunchRegistry({}); calls=[]
    raw=b'{ "watch_folder" : "C:/fixture" }'; observer=object()
    def preview(params,obs):
        assert obs is observer
        calls.append(params)
        return SimpleNamespace(response=raw)
    registry.preview_watcher=preview
    app.tools,app.watcher,app.jobs=registry,observer,object()
    auth,csrf=login(app)
    return app,calls,raw,auth,csrf


def test_encoded_preview_is_sent_verbatim_without_job_access(endpoint):
    app,calls,raw,auth,csrf=endpoint
    result=call(app,'POST',PATH,headers=post_headers(auth,csrf),body={'params':{}})
    assert result.status==200 and result.body==raw and calls==[{}]
    assert result.headers['cache-control']=='no-store'


@pytest.mark.parametrize('mode,status',[('none',401),('cookie',401),('key',401),
    ('csrf',403),('origin',403),('host',421)])
def test_security_runs_before_preview(endpoint,mode,status):
    app,calls,_,auth,csrf=endpoint; headers=post_headers(auth,csrf)
    if mode=='none':headers={}
    elif mode=='cookie':headers.pop('X-Session-Key')
    elif mode=='key':headers.pop('Cookie')
    elif mode=='csrf':headers.pop('X-CSRF-Token')
    elif mode=='origin':headers['Origin']='http://foreign.invalid'
    result=call(app,'POST',PATH,headers=headers,body={'params':{}},
        **({'host':'foreign.invalid:8765'} if mode=='host' else {}))
    assert result.status==status and not calls


@pytest.mark.parametrize('body',[{}, {'params':{},'watch_folder':'C:/override'},
    {'params':{},'seal_digest':'0'*64}, {'params':{},'argv':['x']}])
def test_untrusted_extra_fields_refuse(endpoint,body):
    app,calls,_,auth,csrf=endpoint
    assert call(app,'POST',PATH,headers=post_headers(auth,csrf),body=body).status in (400,422)
    assert not calls


@pytest.mark.parametrize('method',['GET','HEAD','OPTIONS','PUT','DELETE'])
def test_preview_requires_post(endpoint,method):
    app,calls,_,auth,csrf=endpoint
    assert call(app,method,PATH,headers=post_headers(auth,csrf),body={}).status==405
    assert not calls


def test_query_refuses_before_worker(endpoint):
    app,calls,_,auth,csrf=endpoint
    assert call(app,'POST',PATH+'?root=other',headers=post_headers(auth,csrf),body={'params':{}}).status==422
    assert not calls


@pytest.mark.parametrize('failure',[FreshObservationRefused('observation_in_progress'),
    FreshObservationRefused('observation_timeout'),OSError('private/path')])
def test_unavailable_preview_has_fixed_response(endpoint,failure):
    app,_,_,auth,csrf=endpoint
    def fail(*a):raise failure
    app.tools.preview_watcher=fail
    result=call(app,'POST',PATH,headers=post_headers(auth,csrf),body={'params':{}})
    assert result.status==503 and result.json['error']=='TOOL_UNAVAILABLE'
    assert b'private' not in result.body


def test_parameter_errors_stay_attached_to_field(endpoint):
    app,_,_,auth,csrf=endpoint
    def fail(*a):raise ParamRefused('PATH_OUTSIDE_ROOTS:library','resolver_comix_root')
    app.tools.preview_watcher=fail
    result=call(app,'POST',PATH,headers=post_headers(auth,csrf),body={'params':{}})
    assert result.status==422
    assert result.json['details']['errors']==[{'key':'resolver_comix_root','code':'PATH_OUTSIDE_ROOTS:library'}]


@pytest.mark.skipif(os.name!='nt',reason='Windows native helper and temporary-root fixture')
def test_real_list_offers_preview_only_watcher_and_preview_works_without_a_run(tmp_path,registry_fixture):
    """What the page relies on (form PR, agreed in hive #8594): the real list
    and detail give the watcher the same summary, previewable and not
    launchable; its preview answers 200 over a temporary root; and no run
    request reaches the jobs layer."""
    reg,obs,*_=registry_fixture
    app=make_app(tmp_path);app.tools=reg;app.watcher=obs
    submitted=[]
    app.jobs=SimpleNamespace(admit=lambda *a,**k:submitted.append(a) or pytest.fail('run admitted'))
    auth,csrf=login(app)
    listed={t['id']:t for t in call(app,'GET','/api/tools',headers=auth).json['tools']}
    detail=call(app,'GET','/api/tools/watcher',headers=auth).json['tool']
    assert listed['watcher']==detail
    assert detail['launchable'] is False and detail['previewable'] is True
    assert call(app,'POST',PATH,headers=post_headers(auth,csrf),body={'params':{}}).status==200
    assert call(app,'POST','/api/tools/watcher/runs',headers=post_headers(auth,csrf),
        body={'params':{},'seal_digest':'0'*64,'confirm_normal_run':True}).status==404
    assert submitted==[]


@pytest.mark.skipif(os.name!='nt',reason='Windows native helper and temporary-root fixture')
def test_real_registry_worker_parser_root_and_route_compose(tmp_path,registry_fixture):
    reg,obs,source,*_=registry_fixture
    app=make_app(tmp_path);app.tools=reg;app.watcher=obs;app.jobs=object()
    auth,csrf=login(app)
    expected=reg.preview_watcher({},obs).response
    result=call(app,'POST',PATH,headers=post_headers(auth,csrf),body={'params':{}})
    assert result.status==200 and result.body==expected
    dto=json.loads(result.body)
    assert dto['watch_folder']==str(source.parents[2]/'intake')
    assert len(dto)==7 and dto['stop']['mode']=='wait' and dto['readonly'] is False
    assert obs._cache is None
    for path in ('/api/tools/watcher/runs','/api/watcher/start'):
        reply=call(app,'POST',path,headers=post_headers(auth,csrf),
            body={'params':{},'seal_digest':dto['seal_digest'],'confirm_normal_run':True})
        assert reply.status==404
