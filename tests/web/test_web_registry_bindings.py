"""Production dependency selection, no tool birth or real watch-root access."""
from types import SimpleNamespace
import os
import pytest
from comic_automation.web.registry_bindings import RegistryBindings
from comic_automation.web.launch_registry import LaunchRegistry
from comic_automation.web.watcher_observer import WatcherObserver
from comic_automation.web.jobs.store import JobRefused
from comic_automation.web.jobs import runner as r


@pytest.fixture
def binding(monkeypatch):
    reg=LaunchRegistry({});obs=WatcherObserver();calls=[]
    for name in ('verify_admission','verify_watcher_admission','reconstruct','reconstruct_watcher'):
        def record(*args,name=name):
            calls.append((name,args));return name
        monkeypatch.setattr(reg,name,record)
    yield RegistryBindings(reg,obs),calls
    obs.wait_closed()


@pytest.mark.parametrize('watcher',[False,True])
def test_verification_dispatch_keeps_exact_observer(binding,watcher):
    bound,calls=binding;body={'tool':'watcher' if watcher else 'maintenance'}
    name='verify_watcher_admission' if watcher else 'verify_admission'
    assert bound.verify(body)==name
    assert calls==[(name,(body,bound.observer) if watcher else (body,))]


@pytest.mark.parametrize('watcher',[False,True])
def test_reconstruction_dispatch_keeps_exact_observer(binding,watcher):
    bound,calls=binding;body={'tool_id':'watcher' if watcher else 'maintenance'}
    name='reconstruct_watcher' if watcher else 'reconstruct'
    assert bound.reconstruct(body)==name
    assert calls==[(name,(body,bound.observer) if watcher else (body,))]


@pytest.mark.parametrize('method,code',[('verify','INVALID_REQUEST'),('reconstruct','INVALID_COMMAND')])
def test_invalid_document_cannot_select_callback(binding,method,code):
    bound,calls=binding
    with pytest.raises(JobRefused,match='^'+code+'$'):getattr(bound,method)(None)
    assert not calls


@pytest.mark.parametrize('bad',['registry','observer'])
def test_foreign_dependencies_refuse(bad):
    obs=WatcherObserver()
    try:
        with pytest.raises(JobRefused,match='^TRUSTED_REGISTRY_BINDING_REQUIRED$'):
            RegistryBindings(object() if bad=='registry' else LaunchRegistry({}),
                             object() if bad=='observer' else obs)
    finally:obs.wait_closed()


@pytest.mark.parametrize('failure',[None,'start','run'])
def test_runner_main_binds_one_private_observer_and_waits_on_failure(tmp_path,monkeypatch,failure):
    state=SimpleNamespace(config=SimpleNamespace(paths={},python_executable='',fixed_values={}))
    calls=[];seen=[]
    monkeypatch.setattr(r.state_dir,'state_dir_from_env',lambda:tmp_path)
    monkeypatch.setattr(r.state_dir,'inspect_state_dir',lambda *a,**k:state)
    monkeypatch.setattr(r,'admission_identity',lambda:(11,22))
    monkeypatch.setattr(r,'JobStore',lambda value:state)
    def rebuild(self,command,observer):
        calls.append(('reconstruct',observer));return 'fixture-spec'
    monkeypatch.setattr(LaunchRegistry,'reconstruct_watcher',rebuild)
    monkeypatch.setattr(WatcherObserver,'close',lambda self:calls.append(('close',self)) or False)
    monkeypatch.setattr(WatcherObserver,'wait_closed',lambda self:calls.append(('wait',self)))
    def start(store,job,nonce,**kw):
        obs=kw['watcher_start_observer'];bound=kw['registry'].__self__
        assert type(obs) is WatcherObserver and bound.observer is obs
        seen.append(obs)
        assert kw['registry']({'tool_id':'watcher'})=='fixture-spec'
        if failure=='start':raise RuntimeError('start fixture')
        def run():
            if failure=='run':raise RuntimeError('run fixture')
            return {'state':'succeeded'}
        return SimpleNamespace(run=run)
    monkeypatch.setattr(r.Runner,'start',start)
    if failure:
        with pytest.raises(RuntimeError):r.main(['fixture-job','fixture-nonce'])
    else:assert r.main(['fixture-job','fixture-nonce'])==0
    assert len(seen)==1
    assert calls==[('reconstruct',seen[0]),('close',seen[0]),('wait',seen[0])]


@pytest.mark.skipif(os.name!='nt',reason='Windows private state and server ownership')
def test_real_build_server_keeps_shared_observer_and_legacy_unknown(tmp_path,monkeypatch):
    from comic_automation.web import server,state_dir as sd
    from web_support import private_dir
    monkeypatch.setattr(sd,'watcher_watch_folder',lambda:None)
    state=sd.open_state_dir(private_dir(tmp_path/'state'),environ={})
    calls=[];marker=object()
    def verify(self,body,observer):
        calls.append((self,body,observer));return marker
    monkeypatch.setattr(LaunchRegistry,'verify_watcher_admission',verify)
    http=None
    try:
        http,app=server.build_server(state,0)
        store=app.jobs.store
        assert store.watcher_start_observer is app.watcher
        assert store.watcher_observation() is None
        body={'tool':'watcher'}
        assert store.verifier(body) is marker
        assert calls==[(app.tools,body,app.watcher)]
        assert app.tools.tool('maintenance').id=='maintenance'
        with pytest.raises(JobRefused,match='^UNKNOWN_TOOL$'):app.tools.tool('watcher')
    finally:
        if http is not None:http.server_close()
        state.close()
