"""Both Start aliases, common security and real temporary-root admission.

Native integration replaces only scan evidence and runner birth. The actual
registry, helper, observer, verifier, supervisor and private ledger compose.
No real watcher or detached process is launched.
"""
import json
import os
import sqlite3
from types import SimpleNamespace

import pytest

from comic_automation.web.jobs.store import JobRefused
from comic_automation.web.jobs.supervisor import SpawnUnconfirmed
from comic_automation.web.launch_registry import LaunchRegistry, ParamRefused
from web_support import call, login, make_app, post_headers
from test_web_watcher_registry_construction import fixture as registry_fixture  # noqa: F401

ALIASES = ('/api/watcher/start', '/api/tools/watcher/runs')
BODY = dict(params={}, seal_digest='0' * 64, confirm_normal_run=True)


@pytest.fixture(params=ALIASES)
def endpoint(tmp_path, request):
    app = make_app(tmp_path)
    calls = []
    app.tools, app.watcher = LaunchRegistry({}), object()
    def submit(body):
        calls.append(body)
        return {'job_id': 'fixture-job'}
    app.jobs = SimpleNamespace(submit=submit)
    auth, csrf = login(app)
    return app, request.param, calls, auth, csrf


def post(endpoint, body=BODY, **kwargs):
    app, path, _, auth, csrf = endpoint
    return call(app, 'POST', path, headers=post_headers(auth, csrf), body=body, **kwargs)


def test_alias_submits_once_with_only_the_verifiers_intent_fields(endpoint):
    app, _, calls, _, _ = endpoint
    # A display read here would turn cache into an accidental route dependency.
    app.watcher = SimpleNamespace(get=lambda: pytest.fail('Start read the status cache'))
    reply = post(endpoint)
    assert reply.status == 202 and reply.json == {'job_id': 'fixture-job'}
    assert calls == [dict(tool='watcher', params={}, expect_seal_digest='0' * 64,
                          confirm_normal_run=True)]
    assert reply.headers['cache-control'] == 'no-store'


def test_both_aliases_delegate_to_the_same_service(tmp_path, monkeypatch):
    from comic_automation.web import tool_routes
    from comic_automation.web.app import json_response
    app = make_app(tmp_path); auth, csrf = login(app); seen = []
    def shared(value, req):
        assert value is app
        seen.append(req.path)
        return json_response({'shared': True}, 202)
    monkeypatch.setattr(tool_routes, 'start_watcher', shared)
    for path in ALIASES:
        assert call(app, 'POST', path, headers=post_headers(auth,csrf), body=BODY).json == {'shared':True}
    assert seen == list(ALIASES)


@pytest.mark.parametrize('mode,status', [('none',401), ('cookie',401), ('key',401),
    ('csrf',403), ('origin',403), ('host',421), ('content',415)])
def test_security_refuses_before_submit(endpoint, mode, status):
    app, path, calls, auth, csrf = endpoint
    headers = post_headers(auth, csrf)
    if mode == 'none': headers = {}
    elif mode == 'cookie': headers.pop('X-Session-Key')
    elif mode == 'key': headers.pop('Cookie')
    elif mode == 'csrf': headers.pop('X-CSRF-Token')
    elif mode == 'origin': headers['Origin'] = 'http://foreign.invalid'
    elif mode == 'content': headers['Content-Type'] = 'text/plain'
    result = call(app, 'POST', path, headers=headers, body=BODY,
                  **({'host':'foreign.invalid:8765'} if mode == 'host' else {}))
    assert result.status == status and not calls


@pytest.mark.parametrize('method', ['GET','HEAD','OPTIONS','PUT','DELETE'])
def test_methods_refuse_with_allow_post_before_submit(endpoint, method):
    app, path, calls, auth, csrf = endpoint
    result = call(app, method, path, headers=post_headers(auth, csrf), body={})
    assert result.status == 405 and result.headers['allow'] == 'POST'
    assert not calls


@pytest.mark.parametrize('change', ['query', 'params', 'seal_digest', 'confirm_normal_run',
    'watch_folder', 'root', 'pid', 'owner', 'fresh', 'callback', 'argv', 'nonobject'])
def test_invalid_envelope_refuses_before_submit(endpoint, change):
    app, path, calls, auth, csrf = endpoint
    body = dict(BODY)
    if change in BODY: body.pop(change)
    elif change == 'query': path += '?root=untrusted'
    elif change == 'nonobject': body = b'[]'
    else: body[change] = 'untrusted'
    result = call(app, 'POST', path, headers=post_headers(auth, csrf), body=body)
    assert result.status in (400,422) and not calls


@pytest.mark.parametrize('missing', ['tools', 'watcher', 'jobs', 'schema'])
def test_missing_trusted_service_never_submits(endpoint, missing):
    app, _, calls, _, _ = endpoint
    if missing == 'schema': app.tools.tools.pop('watcher')
    else: setattr(app, missing, None)
    result = post(endpoint)
    assert (result.status, result.json['error']) == (503, 'TOOL_UNAVAILABLE')
    assert not calls


@pytest.mark.parametrize('exc,status,code', [
    (JobRefused('WATCHER_RUNNING:watcher_not_absent'),409,'WATCHER_RUNNING'),
    (JobRefused('WATCHER_RUNNING:observation_timeout'),409,'WATCHER_RUNNING'),
    (JobRefused('WATCHER_RUNNING'),409,'WATCHER_RUNNING'),
    (JobRefused('JOB_ACTIVE_OR_WATCHER_UNKNOWN'),409,'INCOMPATIBLE'),
    (JobRefused('JOB_UNCERTAIN'),409,'JOB_UNCERTAIN'),
    (JobRefused('PREVIEW_STALE'),409,'PREVIEW_STALE'),
    (JobRefused('CONFIRMATION_REQUIRED'),409,'CONFIRMATION_REQUIRED'),
    (JobRefused('DETACHED_RUNNER_PARENT_IN_JOB'),409,'LAUNCH_ENVIRONMENT'),
    (JobRefused('SUPERVISOR_NOT_READY'),503,'TOOL_UNAVAILABLE'),
    (JobRefused('WATCHER_RUNNING_OTHER'),503,'TOOL_UNAVAILABLE'),
    (OSError('private/path'),503,'TOOL_UNAVAILABLE'),
    (sqlite3.OperationalError('private/path'),503,'TOOL_UNAVAILABLE'),
])
def test_refusals_preserve_not_started_vs_possibly_started(endpoint, exc, status, code):
    app, _, calls, _, _ = endpoint
    def submit(body):
        calls.append(body)
        raise exc
    app.jobs.submit = submit
    reply = post(endpoint)
    assert (reply.status, reply.json['error']) == (status, code)
    assert len(calls) == 1 and b'private/path' not in reply.body


def test_field_errors_remain_field_errors(endpoint):
    app, _, _, _, _ = endpoint
    def submit(body): raise ParamRefused('PATH_OUTSIDE_ROOTS:library','resolver_comix_root')
    app.jobs.submit = submit
    reply = post(endpoint)
    assert reply.status == 422
    assert reply.json['details']['errors'] == [
        {'key':'resolver_comix_root', 'code':'PATH_OUTSIDE_ROOTS:library'}]


def test_unconfirmed_birth_returns_committed_job_without_retry(endpoint):
    app, _, calls, _, _ = endpoint
    def submit(body):
        calls.append(body)
        raise SpawnUnconfirmed('admitted-job')
    app.jobs.submit = submit
    reply = post(endpoint)
    assert reply.status == 202 and reply.json == {'job_id':'admitted-job', 'spawn':'unconfirmed'}
    assert len(calls) == 1


@pytest.mark.skipif(os.name != 'nt', reason='Windows private ledger and native helper')
@pytest.mark.parametrize('path', ALIASES)
@pytest.mark.parametrize('mode', ['accepted', 'running', 'unknown', 'stale', 'confirm', 'truthy', 'root'])
def test_real_registry_supervisor_ledger_and_fresh_gate(tmp_path, monkeypatch, registry_fixture, path, mode):
    from comic_automation.database import dal
    from comic_automation.web import state_dir as sd, watcher_observer as w
    from comic_automation.web.jobs import supervisor as s
    from comic_automation.web.registry_bindings import RegistryBindings
    from comic_automation.web.watcher_mutex import read_watch_root
    from web_support import private_dir
    reg, obs, source, *_ = registry_fixture
    monkeypatch.setattr(sd, 'watcher_watch_folder', lambda: None)
    state = sd.open_state_dir(private_dir(tmp_path / 'state'), environ={})
    births, scans = [], []
    evidence = ['accepted']
    def observe(*args, **kwargs):
        scans.append(1)
        result = w.unknown()
        if evidence[0] != 'unknown':
            result.update(state='stopped', owner='none', scan_ok=True, reason=None,
                identity_key=read_watch_root(source).mutex_name,
                observed_via=['watch_root','mutex','cim'])
        if evidence[0] == 'running': result.update(state='running', owner='external', pid=123)
        return result
    obs.operation = observe
    # A previously clear card must not authorize either alias after evidence
    # flips. The operation below is still the only mocked native scan input.
    if mode in ('running','unknown'):
        assert obs.get()['state'] == 'stopped'
    evidence[0] = mode
    binding = RegistryBindings(reg, obs)
    jobs = s.Supervisor(state, verifier=binding.verify, watcher_start_observer=obs)
    monkeypatch.setattr(s, 'parent_job_membership', lambda: False)
    # A recorder replaces the detached runner spawn, never requests breakaway.
    monkeypatch.setattr(jobs, '_spawn', lambda row: births.append(row))
    try:
        jobs.start()
        app = make_app(tmp_path); app.tools, app.watcher, app.jobs = reg, obs, jobs
        auth, csrf = login(app)
        preview = call(app, 'POST', '/api/tools/watcher/preview',
                       headers=post_headers(auth,csrf), body={'params':{}})
        assert preview.status == 200
        body = dict(BODY, seal_digest=preview.json['seal_digest'])
        if mode == 'stale': body['seal_digest'] = '0' * 64
        elif mode == 'confirm': body['confirm_normal_run'] = False
        elif mode == 'truthy': body['confirm_normal_run'] = 1
        elif mode == 'root': body['params'] = {'watch_folder':str(tmp_path)}
        reply = call(app, 'POST', path, headers=post_headers(auth,csrf), body=body)
        expected = {'accepted':202, 'running':409, 'unknown':409, 'stale':409,
                    'confirm':409, 'truthy':422, 'root':422}[mode]
        assert reply.status == expected, reply.body
        with dal.connection_scope(jobs.store.database, readonly=True) as db:
            rows = db.execute('SELECT * FROM jobs').fetchall()
        assert len(rows) == len(births) == (1 if mode == 'accepted' else 0)
        assert len(scans) == (2 if mode in ('running','unknown') else 1 if mode == 'accepted' else 0)
        if mode == 'accepted':
            command = json.loads((state.path/'jobs'/reply.json['job_id']/'command.json').read_bytes())
            assert command['tool_id'] == 'watcher' and command['seal']['version'] == 3
            assert command['seal'] == json.loads(rows[0]['seal_json'])
            # Either alias must hit the same holding ledger, never a second spawn.
            other = next(value for value in ALIASES if value != path)
            again = call(app, 'POST', other, headers=post_headers(auth,csrf), body=body)
            assert again.status == 409 and again.json['error'] == 'INCOMPATIBLE'
            assert len(births) == len(scans) == 1
            # The actual production verifier now seals a gracefully stoppable
            # job. Replace only runner birth with a live fixture claim, then
            # prove the Stop route accepts that stored command unchanged.
            from comic_automation.web.jobs import win32
            row=dict(rows[0])
            claim=jobs.store.claim(row['job_id'],row['nonce'],win32.current_identity())
            try:
                current=jobs.store.get(row['job_id'])
                stopped=call(app,'POST','/api/watcher/stop',headers=post_headers(auth,csrf),
                    body={key:current[key] for key in ('job_id','nonce','state_version')})
                assert stopped.status==200,stopped.body
                assert stopped.json['job']['stop_requested_ms'] is not None
                assert stopped.json['job']['state']=='claimed'
            finally:claim.close()
        elif mode in ('running','unknown'):
            assert reply.json['error'] == 'WATCHER_RUNNING'
    finally:
        if not jobs.close(): jobs.wait_closed()
        state.close()
