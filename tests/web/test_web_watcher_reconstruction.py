"""Sealed argv reconstruction uses fresh contained parsing and temporary roots."""
import copy
import os
import threading

import pytest

from comic_automation.web import watcher_parsed_collect as parsed, watcher_defaults_collect as defaults
from comic_automation.web.jobs.store import JobRefused
from test_web_watcher_registry_construction import fixture  # noqa: F401

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows native helper and root identity')


def command(reg, obs, params=None):
    spec=reg.prepare_watcher(params or {}, obs).spec
    return dict(tool_id='watcher', kind='service', readonly=False, dry_run=False,
                effects=['service'], seal=spec.seal_document())


@pytest.mark.parametrize('params',[{}, {'series_resolver':False},
    {'ai_decensor':True,'ai_decensor_models':['mosaic','black_bars']},
    {'resolver_threshold':1}])
def test_fresh_parse_roundtrips_without_default_import_or_parent_import(fixture,monkeypatch,params):
    reg,obs,*_=fixture
    saved=command(reg,obs,params)
    monkeypatch.setattr(defaults,'collect_defaults',lambda *a,**k:pytest.fail('second helper import'))
    real=parsed.collect_parsed; calls=[]
    def collect(*a,**kw):
        assert threading.current_thread().name=='watcher-observation'
        calls.append(a)
        return real(*a,**kw)
    monkeypatch.setattr(parsed,'collect_parsed',collect)
    rebuilt=reg.reconstruct_watcher(saved,obs)
    assert rebuilt.seal_document()==saved['seal'] and len(calls)==1 and obs._cache is None


@pytest.mark.parametrize('tail',[
    ['--ai-decensor','--ai-decensor-model','mosaic','--ai-decensor-model','mosaic'],
    ['--series-resolver','--resolver-threshold','0.950'],
    ['--series-resolver','--series-resolver','--resolver-threshold','0.95'],
    ['--stop-file','C:/unused-stop-file'], ['--bogus'],
])
def test_noncanonical_or_cli_only_argv_refuses(fixture,tail):
    reg,obs,*_=fixture
    saved=command(reg,obs)
    saved['seal']['arguments']=saved['seal']['arguments'][:4]+tail
    with pytest.raises(JobRefused,match='^ARGV_ROUND_TRIP_FAILED$'):
        reg.reconstruct_watcher(saved,obs)


@pytest.mark.parametrize('head', [
    ['-X', 'utf8', '-m', 'scripts.other'],
    ['-m', 'scripts.cbz_watcher'],
    ['-X'],
])
def test_changed_invocation_head_refuses_before_parser_birth(fixture, monkeypatch, head):
    reg, obs, *_ = fixture
    saved = command(reg, obs)
    saved['seal']['arguments'] = head
    calls = []
    def forbidden(*args, **kwargs):
        calls.append(True)
        raise AssertionError('invalid invocation reached parser launch')
    monkeypatch.setattr(parsed, 'collect_parsed', forbidden)
    with pytest.raises(JobRefused, match='^ARGV_ROUND_TRIP_FAILED$'):
        reg.reconstruct_watcher(saved, obs)
    assert not calls


@pytest.mark.parametrize('role',['source','registry','interpreter'])
def test_changed_sealed_inputs_refuse_before_parser_birth(fixture,monkeypatch,role):
    reg,obs,source,schema,*_=fixture
    saved=command(reg,obs)
    if role=='source':source.write_bytes(source.read_bytes()+b'\n# changed\n')
    elif role=='registry':schema.write_bytes(schema.read_bytes()+b' ')
    else:
        next(f for f in saved['seal']['files'] if f['role']==role)['sha256']='0'*64
    monkeypatch.setattr(parsed,'collect_parsed',lambda *a,**k:pytest.fail('changed input executed'))
    with pytest.raises(JobRefused,match='^LAUNCH_INPUT_CHANGED:'+role+'$'):
        reg.reconstruct_watcher(saved,obs)


def test_explicit_cross_role_path_is_rechecked(fixture):
    reg,obs,_,_,paths,*_=fixture
    saved=command(reg,obs)
    saved['seal']['arguments']+=['--resolver-comix-root',str(paths['resolver_quarantine_root'])]
    with pytest.raises(JobRefused,match='^PATH_OUTSIDE_ROOTS:library$'):
        reg.reconstruct_watcher(saved,obs)


@pytest.mark.parametrize('field,value',[('cwd','C:/other'),('executable','C:/other.exe'),
    ('environment',{'PYTHONPATH':'C:/other'})])
def test_sealed_dependencies_refuse_before_parser_birth(fixture,monkeypatch,field,value):
    reg,obs,*_=fixture
    saved=command(reg,obs);saved['seal'][field]=value
    monkeypatch.setattr(parsed,'collect_parsed',lambda *a,**k:pytest.fail('changed dependency executed'))
    with pytest.raises(JobRefused,match='^RECONSTRUCTED_LAUNCH_CHANGED$'):
        reg.reconstruct_watcher(saved,obs)


def test_full_seal_including_physical_root_binding_is_compared(fixture):
    reg,obs,*_=fixture
    saved=command(reg,obs)
    saved['seal']['watcher_start']['root_identity'][1]+=1
    with pytest.raises(JobRefused,match='^RECONSTRUCTED_LAUNCH_CHANGED$'):
        reg.reconstruct_watcher(saved,obs)


def test_service_classification_is_required_before_work(fixture,monkeypatch):
    reg,obs,*_=fixture
    saved=command(reg,obs);saved['readonly']=True
    monkeypatch.setattr(obs,'_prepare_registry',lambda *a:pytest.fail('classification entered worker'))
    with pytest.raises(JobRefused,match='^WATCHER_START_CLASSIFICATION_CHANGED$'):
        reg.reconstruct_watcher(saved,obs)


def test_command_is_snapshotted_before_worker_reads_root(fixture):
    reg,obs,*_=fixture
    saved=command(reg,obs); expected=copy.deepcopy(saved['seal']); read=obs.root_reader
    def changed(path):
        saved['seal']['arguments'].append('--bogus')
        return read(path)
    obs.root_reader=changed
    assert reg.reconstruct_watcher(saved,obs).seal_document()==expected


def test_generic_registry_remains_unlaunchable(fixture):
    reg,obs,*_=fixture
    saved=command(reg,obs)
    with pytest.raises(JobRefused,match='^UNKNOWN_TOOL$'):
        reg.reconstruct(saved)
