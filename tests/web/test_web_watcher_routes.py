"""Status route security ordering and no alternate observation paths."""
from types import SimpleNamespace

import pytest

from comic_automation.web.watcher_observer import unknown
from web_support import HOST, PORT, call, login, make_app, post_headers


@pytest.fixture
def endpoint(tmp_path):
    app = make_app(tmp_path)
    calls = []
    app.watcher = SimpleNamespace(get=lambda: calls.append(1) or unknown())
    auth, csrf = login(app)
    return app, calls, auth, csrf


def test_authenticated_route_returns_exact_direct_dto_and_no_store_access(endpoint):
    app, calls, auth, _ = endpoint
    app.jobs = object()  # any admission/ledger access would fail
    reply = call(app, 'GET', '/api/watcher', headers=auth)
    assert reply.status == 200 and reply.json == unknown() and calls == [1]
    assert reply.headers['cache-control'] == 'no-store'
    assert call(app, 'GET', '/api/health', headers=auth).json['watcher_state'] == 'unknown'


@pytest.mark.parametrize('auth_kind,status', [('none',401),('cookie',401),('key',401),('launcher',401),('foreign',421)])
def test_common_gates_run_before_any_observation(endpoint, auth_kind, status):
    app, calls, auth, _ = endpoint
    headers = {'none':{},'cookie':{'Cookie':auth['Cookie']},'key':{'X-Session-Key':auth['X-Session-Key']},
               'launcher':{'X-Launcher-Secret':app.secrets.launcher_secret},'foreign':auth}[auth_kind]
    assert call(app,'GET','/api/watcher',headers=headers,
                host='foreign.localhost:8765' if auth_kind=='foreign' else HOST).status == status
    assert calls == []


@pytest.mark.parametrize('method', ['HEAD','OPTIONS','POST','PUT','PATCH','DELETE'])
def test_every_other_method_is_405_after_valid_security(endpoint, method):
    app, calls, auth, csrf = endpoint
    reply = call(app,method,'/api/watcher',headers=post_headers(auth,csrf),body={})
    assert reply.status == 405 and reply.headers['allow'] == 'GET' and calls == []


def test_invalid_mutation_security_is_not_replaced_by_405(endpoint):
    app,calls,auth,_ = endpoint
    assert call(app,'POST','/api/watcher',headers=auth,body={}).status == 403
    assert call(app,'POST','/api/watcher',body={}).status == 401
    assert calls == []


@pytest.mark.parametrize('path,body,extra', [('/api/watcher?root=private',None,{}),
    ('/api/watcher?refresh',None,{}),('/api/watcher?',None,{'Content-Length':'1'}),
    ('/api/watcher',b'{}',{}),('/api/watcher',None,{'Content-Length':'invalid'}),
    ('/api/watcher',None,{'Transfer-Encoding':'chunked'})])
def test_no_query_body_or_freshness_override_reaches_observation(endpoint,path,body,extra):
    app,calls,auth,_=endpoint
    assert call(app,'GET',path,headers={**auth,**extra},body=body).status == 400
    assert calls == []


def test_no_service_is_honest_unknown(endpoint):
    app,calls,auth,_=endpoint
    del app.watcher
    assert call(app,'GET','/api/watcher',headers=auth).json == unknown()
    assert calls == []


def test_unavailable_service_is_200_unknown_without_exception_text(endpoint):
    app,calls,auth,_=endpoint
    def fail(): raise OSError('C:/private/path')
    app.watcher = SimpleNamespace(get=fail)
    reply = call(app,'GET','/api/watcher',headers=auth)
    assert reply.status == 200 and reply.json == unknown()
    assert b'private' not in reply.body


def test_real_worker_root_parser_and_authenticated_route_compose(tmp_path):
    from comic_automation.web.watcher_observer import WatcherObserver, observe
    from comic_automation.web.watcher_mutex import MutexEvidence
    from comic_automation.web.watcher_process import parse_snapshot
    root = tmp_path / 'intake'; root.mkdir()
    source = tmp_path / 'fixture.py'; source.write_text(f'WATCH_FOLDER = {str(root)!r}\n')
    app = make_app(tmp_path)
    def fixture_observation(deadline, cancelled, source):
        return observe(deadline,cancelled,source=source,
            mutex_probe=lambda root:MutexEvidence('absent'),
            scanner=lambda *args:parse_snapshot(b'{"complete":true,"rows":[]}'))
    app.watcher = WatcherObserver(source=source,operation=fixture_observation)
    try:
        auth,_=login(app)
        first=call(app,'GET','/api/watcher',headers=auth).json
        assert first['state']=='stopped' and first['owner']=='none' and first['scan_ok'] is True
        assert first['cached'] is False and first['age_ms']==0 and first['observed_at'].endswith('+00:00')
        assert first['observed_via']==['watch_root','mutex','cim']
        assert str(tmp_path) not in str(first) and len(first)==12
        second=call(app,'GET','/api/watcher',headers=auth).json
        assert second['cached'] and second['observed_at']==first['observed_at']
    finally:
        assert app.watcher.close()
