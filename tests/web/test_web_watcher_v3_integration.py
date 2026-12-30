"""V3 reconstruction and pre-birth runner integration on temporary state."""
from dataclasses import replace
import os
import threading
import pytest
from comic_automation.database import dal
from comic_automation.web import watcher_parsed_collect as parsed, watcher_stop_launch as launch
from comic_automation.web.jobs.launch_spec import WatcherStopBinding
from comic_automation.web.jobs.store import JobRefused, VerifiedRequest
from test_web_watcher_registry_construction import fixture as registry_fixture  # noqa: F401
from test_web_watcher_start_gates import fixture as runner_fixture, stopped  # noqa: F401

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows helper/private runner state')


def graceful(spec):
    return replace(spec, watcher_stop=WatcherStopBinding(), stop_policy='watcher-graceful-v1')


def saved(spec):
    return dict(tool_id='watcher', kind='service', readonly=False, dry_run=False,
                effects=['service'], seal=spec.seal_document())


def test_real_registry_builds_v3_and_keeps_old_v2_reconstruction(registry_fixture):
    reg, obs, *_ = registry_fixture
    original = reg.prepare_watcher({},obs).spec
    v3 = graceful(original); command = saved(v3)
    assert reg.reconstruct_watcher(command,obs).seal_document() == command['seal']
    assert reg.prepare_watcher({},obs).spec.seal_document() == original.seal_document()
    assert original.seal_document()['version'] == 3
    old=replace(original,watcher_stop=None,stop_policy='wait')
    assert old.seal_document()['version']==2
    assert reg.reconstruct_watcher(saved(old),obs).seal_document()==old.seal_document()


@pytest.mark.parametrize('mode',['missing','bad-path','policy','downgrade'])
def test_bad_v3_policy_refuses_before_parser_birth(registry_fixture,monkeypatch,mode):
    reg, obs, *_ = registry_fixture
    command = saved(graceful(reg.prepare_watcher({},obs).spec))
    if mode == 'missing': command['seal'].pop('watcher_stop')
    elif mode == 'bad-path': command['seal']['watcher_stop']['relative_path'] = '../outside'
    elif mode == 'policy': command['seal']['stop_policy'] = 'wait'
    else: command['seal']['version'] = 2
    monkeypatch.setattr(parsed,'collect_parsed',lambda *a,**kw:pytest.fail('bad seal launched parser'))
    with pytest.raises(JobRefused): reg.reconstruct_watcher(command,obs)


def admit_v3(fixture):
    state, spec, _, observer, store, start, calls, releases = fixture
    spec = graceful(spec)
    request = VerifiedRequest('watcher','tester',spec.seal_document(),kind='service',
                              readonly=False,dry_run=False,effects=('service',))
    db = store(request=request,watcher_start_observer=observer())
    return state, spec, observer, db, db.admit({}), start, calls, releases


def test_runner_uses_retained_derivation_then_fence_and_fresh_consume(runner_fixture,monkeypatch):
    from comic_automation.web.jobs import watcher_gate
    state, spec, observer, db, row, start, calls, _ = admit_v3(runner_fixture)
    events = []; derive = launch.prepare_stop_launch; check = db.check_before_create; consume = watcher_gate.consume
    fresh = watcher_gate.fresh_proof
    def derived(*a,**kw):
        assert threading.current_thread().name == 'watcher-observation'
        events.append('derive'); return derive(*a,**kw)
    def checked(*a,**kw): events.append('fence'); return check(*a,**kw)
    def consumed(*a,**kw): events.append('consume'); return consume(*a,**kw)
    def observed(*a,**kw): events.append('fresh'); return fresh(*a,**kw)
    monkeypatch.setattr(launch,'prepare_stop_launch',derived)
    monkeypatch.setattr(db,'check_before_create',checked)
    monkeypatch.setattr(watcher_gate,'consume',consumed)
    monkeypatch.setattr(watcher_gate,'fresh_proof',observed)
    start(db,row,observer(clock=lambda:0.),registry=lambda _:spec)
    path = state.path/'jobs'/row['job_id']/'stop.request'
    assert len(calls) == 1 and calls[0][0][2] == spec.arguments+('--stop-file',str(path))
    assert events == ['derive','fresh','fence','consume'] and not path.exists()


@pytest.mark.parametrize('mode',['present','late','intent','late-fence'])
def test_runner_derivation_refusals_never_attempt_birth(runner_fixture,monkeypatch,mode):
    state, spec, observer, db, row, start, calls, _ = admit_v3(runner_fixture)
    now = [0.]; obs = observer(clock=lambda:now[0]); derive = launch.prepare_stop_launch
    if mode == 'present': (state.path/'jobs'/row['job_id']/'stop.request').touch()
    def changed(*a,**kw):
        value = derive(*a,**kw)
        if mode == 'late': now[0] = 6.
        if mode == 'intent':
            with dal.connection_scope(db.database) as connection:
                connection.execute('UPDATE jobs SET stop_requested_ms=1 WHERE job_id=?',(row['job_id'],))
        return value
    monkeypatch.setattr(launch,'prepare_stop_launch',changed)
    if mode == 'late-fence':
        check = db.check_before_create
        def late_fence(*a,**kw):
            check(*a,**kw); now[0] = 6.
        monkeypatch.setattr(db,'check_before_create',late_fence)
    owner = start(db,row,obs,registry=lambda _:spec)
    assert calls == [] and owner.row['state'] == 'refused'


def test_blocked_derivation_retains_claim_until_cleanup(runner_fixture,monkeypatch):
    _, spec, observer, db, row, start, calls, releases = admit_v3(runner_fixture)
    entered, release = threading.Event(), threading.Event(); releases.append(release)
    derive = launch.prepare_stop_launch; now = [0.]
    def blocked(*a,**kw):
        entered.set(); now[0] = 1.; release.wait(); return derive(*a,**kw)
    monkeypatch.setattr(launch,'prepare_stop_launch',blocked)
    owner = start(db,row,observer(budget=.05,clock=lambda:now[0]),registry=lambda _:spec)
    assert entered.is_set() and calls == []
    owner.tick()
    assert not owner.claim._closed
    release.set()


def test_job_directory_replacement_during_fresh_scan_never_attempts_birth(runner_fixture):
    state, spec, observer, db, row, start, calls, _ = admit_v3(runner_fixture)
    def observed(*a,**kw):
        job = state.path/'jobs'/row['job_id']
        job.rename(job.with_name(job.name+'-saved')); job.mkdir()
        return stopped()
    owner = start(db,row,observer(observed,clock=lambda:0.),registry=lambda _:spec)
    assert calls == [] and owner.row['state'] == 'refused'


@pytest.mark.parametrize('mode',['missing','bad-path','policy','downgrade'])
def test_admission_gate_rejects_bad_v3_before_observation(runner_fixture,mode):
    _, spec, _, observer, store, *_ = runner_fixture
    seal = graceful(spec).seal_document()
    if mode == 'missing': seal.pop('watcher_stop')
    elif mode == 'bad-path': seal['watcher_stop']['relative_path'] = '../outside'
    elif mode == 'policy': seal['stop_policy'] = 'wait'
    else: seal['version'] = 2
    request = VerifiedRequest('watcher','tester',seal,kind='service',readonly=False,dry_run=False,effects=('service',))
    attempts = []
    def observed(*a,**kw):
        attempts.append(1); return stopped()
    db = store(request=request,watcher_start_observer=observer(observed,clock=lambda:0.))
    with pytest.raises(JobRefused): db.admit({})
    assert attempts == []


@pytest.mark.parametrize('identity', [(True,1),(0,1)])
def test_final_store_fence_rejects_invalid_job_identity_directly(runner_fixture,identity):
    from comic_automation.web.jobs import win32
    _, _, _, db, row, *_ = admit_v3(runner_fixture)
    with db.claim(row['job_id'],row['nonce'],win32.current_identity()) as claim:
        with pytest.raises(JobRefused,match='^INVALID_JOB_DIRECTORY_IDENTITY$'):
            db.check_before_create(claim,2,job_identity=identity)


def test_private_composer_rejects_wire_stop_binding_before_operation(registry_fixture,monkeypatch):
    from comic_automation.web.watcher_registry import _prepare_watcher
    _, observer, *_ = registry_fixture
    monkeypatch.setattr(observer,'_prepare_registry',lambda *a:pytest.fail('bad binding reached operation'))
    with pytest.raises(JobRefused,match='^INVALID_WATCHER_STOP_BINDING$'):
        _prepare_watcher(observer,lambda *a:pytest.fail('bad binding built template'),
                         stop_binding=WatcherStopBinding().document())
