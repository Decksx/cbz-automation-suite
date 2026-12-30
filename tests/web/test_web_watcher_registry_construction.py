"""Actual registry/helper/default policy composition over temporary sources."""
import ast
import hashlib
import json
import os
from pathlib import Path
import sys
import threading

import pytest

from comic_automation.web import launch_registry as lr, watcher_defaults_collect as dc
from comic_automation.web.jobs.store import JobRefused
from comic_automation.web.watcher_mutex import read_watch_root
from comic_automation.web.watcher_observer import WatcherObserver
from comic_automation.web import watcher_defaults

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows native helper and root identity')


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    repo = tmp_path / 'repo'
    for name in ('scripts', 'comic_automation', 'comic_automation/web'):
        directory = repo / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / '__init__.py').write_text('')
    (repo / 'comic_automation/web/watcher_defaults.py').write_bytes(Path(watcher_defaults.__file__).read_bytes())
    roots = {role: tmp_path / role for role in ('library', 'quarantine', 'decensor_archive')}
    for root in roots.values(): root.mkdir()
    defaults = {key: roots[role] / key for key, role in (
        ('resolver_comix_root','library'),('resolver_manga_root','library'),
        ('resolver_quarantine_root','quarantine'),('ai_decensor_archive_dir','decensor_archive'))}
    for path in defaults.values(): path.mkdir()
    intake = tmp_path / 'intake'; intake.mkdir()
    real_source = Path(__file__).parents[2] / 'scripts/cbz_watcher.py'
    fn = next(n for n in ast.parse(real_source.read_bytes()).body
              if isinstance(n,ast.FunctionDef) and n.name=='build_argument_parser')
    prefix = ("import argparse,os\nfrom pathlib import Path\n"
              f"WATCH_FOLDER = {str(intake)!r}\n"
              f"if os.getpid()=={os.getpid()}: raise AssertionError('parent import forbidden')\n"
              f"SERIES_RESOLVER_ROOTS={{'comix':Path({str(defaults['resolver_comix_root'])!r}),"
              f"'manga':Path({str(defaults['resolver_manga_root'])!r})}}\n"
              f"SERIES_RESOLVER_QUARANTINE_ROOT=Path({str(defaults['resolver_quarantine_root'])!r})\n"
              "SERIES_RESOLVER_THRESHOLD=.95\n"
              f"AI_DECENSOR_ARCHIVE_DIR=Path(os.environ.get('CBZ_FIXTURE_ROOT',{str(defaults['ai_decensor_archive_dir'])!r}))\n")
    for name in ('QUARANTINE_ROOT','PROCESSING_ROOT','REVIEW_ROOT','CAMELIA_ROOT','CAMELIA_PYTHON',
                 'AI_DECENSOR_BACKUP_DIR','DEFAULT_REGISTRY'):
        prefix += f"{name}=Path({str(tmp_path/name)!r})\n"
    source = repo / 'scripts/cbz_watcher.py'
    source.write_text(prefix + ast.unparse(fn) + "\n", encoding='utf-8')
    schemas = repo / 'schemas'; schemas.mkdir()
    schema = schemas / 'watcher.json'
    schema.write_bytes((lr.SCHEMA_DIR/'watcher.json').read_bytes())
    registry = lr.LaunchRegistry({role:(str(p),) for role,p in roots.items()},sys.executable,
                                schema_dir=schemas,environ={'SYSTEMROOT':os.environ['SYSTEMROOT'],
                                                          'CBZ_FIXTURE_ROOT':'Z:/host-override'})
    original_import = lr.importlib.import_module
    def guarded_import(name, *a, **k):
        assert name != 'scripts.cbz_watcher', 'watcher imported in parent'
        return original_import(name,*a,**k)
    monkeypatch.setattr(lr.importlib,'import_module',guarded_import)
    calls = []
    original = dc.collect_defaults
    def collect(*args, **kwargs):
        assert threading.current_thread().name == 'watcher-observation'
        calls.append(args)
        return original(*args,**kwargs)
    monkeypatch.setattr(dc,'collect_defaults',collect)
    def root_reader(path):
        assert path == source
        return read_watch_root(path)
    observer = WatcherObserver(source=source,root_reader=root_reader,
                               operation=lambda *a,**k:pytest.fail('preview scan'))
    yield registry,observer,source,schema,defaults,calls
    observer.wait_closed()


def test_registry_builds_v3_seal_with_real_fresh_defaults_and_omission(fixture):
    reg, obs, source, schema, defaults, calls = fixture
    result = reg.prepare_watcher({'ai_decensor':True},obs)
    doc = result.spec.seal_document()
    assert doc['version']==3 and result.watch_folder==str(source.parents[2]/'intake')
    assert doc['stop_policy']=='watcher-graceful-v1'
    assert doc['watcher_stop']=={'version':1,'policy':'job-stop-file-v1','relative_path':'stop.request'}
    assert doc['cwd']==str(source.parent.parent)
    for flag in ('--resolver-comix-root','--resolver-manga-root','--resolver-quarantine-root','--ai-decensor-archive-dir'):
        assert flag not in doc['arguments']
    assert doc['outcome_id']=='watcher-exit-v1'
    assert calls[0][4]==tuple(defaults)
    assert 'CBZ_FIXTURE_ROOT' not in calls[0][1]
    assert calls[0][3]==hashlib.sha256(source.read_bytes()).hexdigest()
    assert next(f['sha256'] for f in doc['files'] if f['role']=='registry')==hashlib.sha256(schema.read_bytes()).hexdigest()
    assert obs._cache is None


def test_explicit_path_is_emitted_but_not_requested_as_a_default(fixture):
    reg, obs, _, _, defaults, calls = fixture
    key='resolver_comix_root'
    result=reg.prepare_watcher({key:str(defaults[key])},obs)
    args=result.spec.arguments
    assert args[args.index('--resolver-comix-root')+1]==str(defaults[key])
    assert key not in calls[0][4]


def test_inactive_paths_are_not_requested_or_checked(fixture):
    reg,obs,_,_,_,calls=fixture
    result=reg.prepare_watcher({'series_resolver':False},obs)
    assert calls[0][4]==() and result.spec.arguments==('-X','utf8','-m','scripts.cbz_watcher',
        '--number-style-registry',lr.DEFAULT_NUMBER_STYLE_REGISTRY)


@pytest.mark.parametrize('params', [{'watch_folder':'C:/override'}, {'resolver_threshold':True},
                                     {'series_resolver':False,'resolver_comix_root':''}])
def test_invalid_parameters_refuse_before_helper_birth(fixture, params, monkeypatch):
    reg,obs,*_=fixture
    monkeypatch.setattr(dc,'collect_defaults',lambda *a,**k:pytest.fail('invalid request launched helper'))
    with pytest.raises(lr.ParamRefused,match='INVALID_PARAMETERS'):
        reg.prepare_watcher(params,obs)


def test_default_must_obey_its_own_role(fixture):
    reg,obs,source,_,defaults,_=fixture
    text=source.read_text()
    source.write_text(text.replace(str(defaults['resolver_comix_root']).replace('\\','\\\\'),
                                   str(defaults['resolver_quarantine_root']).replace('\\','\\\\')))
    with pytest.raises(lr.ParamRefused) as exc:
        reg.prepare_watcher({},obs)
    assert str(exc.value)=='PATH_OUTSIDE_ROOTS:library' and exc.value.key=='resolver_comix_root'


def test_changed_schema_is_rebuilt_not_read_from_constructor_cache(fixture):
    reg,obs,_,schema,_,_=fixture
    raw=json.loads(schema.read_text())
    raw['module']='scripts.other'
    schema.write_text(json.dumps(raw))
    with pytest.raises(JobRefused,match='INVALID_WATCHER_SCHEMA'):
        reg.prepare_watcher({},obs)


def test_source_change_after_root_read_refuses_before_helper_executes_source(fixture):
    reg,obs,source,*_=fixture
    marker=source.parent/'executed'
    source.write_text("from pathlib import Path\n"+f"Path({str(marker)!r}).touch()\n"+source.read_text())
    read=obs.root_reader
    def changed(path):
        value=read(path); source.write_text(source.read_text()+'# drift\n'); return value
    obs.root_reader=changed
    with pytest.raises(JobRefused) as exc:
        reg.prepare_watcher({},obs)
    assert not marker.exists()
    assert str(exc.value) == 'TOOL_UNAVAILABLE'


def test_schema_change_during_helper_work_refuses_final_file_seal(fixture,monkeypatch):
    reg,obs,_,schema,_,_=fixture
    original=dc.collect_defaults
    def changed(*a,**k):
        value=original(*a,**k)
        schema.write_bytes(schema.read_bytes()+b' ')
        return value
    monkeypatch.setattr(dc,'collect_defaults',changed)
    with pytest.raises(JobRefused,match='LAUNCH_INPUT_CHANGED:registry'):
        reg.prepare_watcher({},obs)


def test_caller_parameters_are_snapshotted_before_worker_execution(fixture):
    reg,obs,*_=fixture
    supplied = {'ai_decensor': True, 'ai_decensor_models': ['black_bars']}
    read = obs.root_reader
    def changed(path):
        supplied['ai_decensor_models'].append('invalid-stage')
        return read(path)
    obs.root_reader = changed
    result = reg.prepare_watcher(supplied, obs)
    args = result.spec.arguments
    assert args[args.index('--ai-decensor-model')+1] == 'black_bars'
    assert supplied['ai_decensor_models'] == ['black_bars', 'invalid-stage']


def test_no_public_tool_or_admission_path_is_enabled(fixture):
    reg,obs,*_=fixture
    reg.prepare_watcher({},obs)
    with pytest.raises(JobRefused,match='UNKNOWN_TOOL'):
        reg.preview({'tool':'watcher','params':{}})


def test_foreign_observer_refuses_before_private_builder(fixture, monkeypatch):
    reg, *_ = fixture
    from comic_automation.web import watcher_registry
    monkeypatch.setattr(watcher_registry, '_prepare_watcher',
                        lambda *a, **k: pytest.fail('foreign observer entered worker'))
    with pytest.raises(JobRefused, match='^TOOL_UNAVAILABLE$'):
        reg.prepare_watcher({}, object())
