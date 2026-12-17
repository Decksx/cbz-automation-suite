"""Preview binding is necessary for watcher admission, never absence authority."""
import copy
import os
from types import SimpleNamespace
import pytest
from comic_automation.web.launch_registry import LaunchRegistry
from comic_automation.web.jobs.store import JobRefused, JobStore
from comic_automation.web import state_dir as sd, watcher_observer as w
from comic_automation.web.watcher_mutex import MutexEvidence
from comic_automation.web.watcher_process import parse_snapshot
from comic_automation.database import dal
from test_web_watcher_registry_construction import fixture as registry_fixture  # noqa: F401
from web_support import private_dir


def supplied(digest='a'*64):
    return dict(tool='watcher',params={},expect_seal_digest=digest,confirm_normal_run=True)


@pytest.mark.parametrize('change',[{'extra':1},{'tool':'other'}, {'expect_seal_digest':None},
    {'expect_seal_digest':'A'*64},{'confirm_normal_run':1},{'confirm_normal_run':'true'}])
def test_invalid_shape_refuses_before_registry_work(monkeypatch,change):
    reg=LaunchRegistry({}); body=supplied();body.update(change)
    monkeypatch.setattr(reg,'preview_watcher',lambda *a:pytest.fail('invalid request entered preview'))
    with pytest.raises(JobRefused,match='^(INVALID_REQUEST|UNKNOWN_TOOL)$'):
        reg.verify_watcher_admission(body,object())


@pytest.mark.parametrize('missing',list(supplied()))
def test_missing_fields_refuse_before_registry_work(monkeypatch,missing):
    reg=LaunchRegistry({});body=supplied();del body[missing]
    monkeypatch.setattr(reg,'preview_watcher',lambda *a:pytest.fail('incomplete request entered preview'))
    with pytest.raises(JobRefused,match='^INVALID_REQUEST$'):
        reg.verify_watcher_admission(body,object())


@pytest.mark.parametrize('stale,confirmed,expected',[(True,True,'PREVIEW_STALE'),
    (True,False,'PREVIEW_STALE'),(False,False,'CONFIRMATION_REQUIRED')])
def test_digest_and_confirmation_are_independent(monkeypatch,stale,confirmed,expected):
    reg=LaunchRegistry({});body=supplied();body['confirm_normal_run']=confirmed
    monkeypatch.setattr(reg,'preview_watcher',lambda *a:SimpleNamespace(
        preview=SimpleNamespace(seal_digest=('b' if stale else 'a')*64,request=object())))
    with pytest.raises(JobRefused,match='^'+expected+'$'):
        reg.verify_watcher_admission(body,object())


def test_browser_request_is_snapshotted_before_preview_work(monkeypatch):
    reg=LaunchRegistry({});body=supplied();body['params']={'ai_decensor_models':['mosaic']}
    expected=copy.deepcopy(body['params']);request=object();observer=object()
    def preview(params,obs):
        body['params']['ai_decensor_models'].append('black_bars')
        body['expect_seal_digest']='b'*64
        assert params==expected and obs is observer
        return SimpleNamespace(preview=SimpleNamespace(seal_digest='a'*64,request=request))
    monkeypatch.setattr(reg,'preview_watcher',preview)
    assert reg.verify_watcher_admission(body,observer) is request


@pytest.mark.skipif(os.name!='nt',reason='Windows native parser and root identity')
def test_real_verifier_rebuilds_service_request_and_refuses_changed_preview(registry_fixture):
    reg,obs,*_=registry_fixture
    first=reg.preview_watcher({},obs)
    body=supplied(first.preview.seal_digest)
    result=reg.verify_watcher_admission(body,obs)
    assert result==first.preview.request and result.kind=='service' and result.readonly is False
    body['params']={'resolver_threshold':.99}
    with pytest.raises(JobRefused,match='^PREVIEW_STALE$'):
        reg.verify_watcher_admission(body,obs)


@pytest.mark.skipif(os.name!='nt',reason='Windows private ledger and native parser')
@pytest.mark.parametrize('absent',[True,False])
def test_real_ledger_requires_fresh_proof_independent_of_preview(tmp_path,registry_fixture,monkeypatch,absent):
    reg,obs,source,*_=registry_fixture
    pv=reg.preview_watcher({},obs)
    attempts=[]
    def observe(deadline,cancelled,**kw):
        attempts.append(True)
        if absent:
            return w.observe(deadline,cancelled,source=source,
                mutex_probe=lambda root:MutexEvidence('absent'),
                scanner=lambda *a:parse_snapshot(b'{"complete":true,"rows":[]}'))
        return w.unknown('fixture_unknown')
    obs.operation=observe
    monkeypatch.setattr(sd,'watcher_watch_folder',lambda:None)
    state=sd.open_state_dir(private_dir(tmp_path/'state'),environ={})
    try:
        store=JobStore(state,verifier=lambda body:reg.verify_watcher_admission(body,obs),
            watcher_start_observer=obs,watcher_observation=lambda:pytest.fail('legacy observer'))
        if absent:
            row=store.admit(supplied(pv.preview.seal_digest))
            assert row['state']=='admitted' and row['tool_id']=='watcher'
        else:
            with pytest.raises(JobRefused,match='^WATCHER_RUNNING:'):
                store.admit(supplied(pv.preview.seal_digest))
        with dal.connection_scope(state.path/'console.sqlite3',readonly=True) as db:
            assert db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]==int(absent)
        assert attempts==[True]
    finally:
        state.close()
