"""Trusted template/root composition on disposable sources; no real watcher."""
from dataclasses import replace
import hashlib
import os
from pathlib import Path

import pytest

from comic_automation.web.jobs.launch_spec import FileSeal, LaunchSpec
from comic_automation.web.jobs.store import JobRefused
from comic_automation.web.watcher_observer import PreviewWatchRoot, WatcherObserver
from comic_automation.web.watcher_preview import compose_watcher_spec


@pytest.fixture(autouse=True)
def _only_fixture_source(monkeypatch, tmp_path):
    """A broken producer may lose its source; never let a control read defaults."""
    from comic_automation.web import watcher_mutex
    original = watcher_mutex.watcher_watch_folder
    def read(source=None):
        assert source is not None and Path(source).parent == tmp_path / 'scripts', 'non-fixture source read'
        return original(source)
    monkeypatch.setattr(watcher_mutex, 'watcher_watch_folder', read)


@pytest.fixture
def inputs(tmp_path):
    intake = tmp_path / 'Intake'
    intake.mkdir()
    scripts = tmp_path / 'scripts'
    scripts.mkdir()
    source = scripts / 'cbz_watcher.py'
    source.write_text(f'WATCH_FOLDER = {str(intake)!r}\nraise AssertionError("imported")\n')
    interpreter, schema = tmp_path / 'python.exe', tmp_path / 'watcher.json'
    interpreter.write_bytes(b'fixture interpreter')
    schema.write_bytes(b'fixture registry')
    files = tuple(FileSeal(role, path, hashlib.sha256(path.read_bytes()).hexdigest())
                  for role, path in [('source', source), ('registry', schema), ('interpreter', interpreter)])
    template = LaunchSpec(interpreter, ('-X', 'utf8', '-m', 'scripts.cbz_watcher'), tmp_path,
                          {'PYTHONUTF8': '1'}, files, 'exit-code-v1', lambda code: 'wrong')
    observer = WatcherObserver(source=source, operation=lambda *a, **k: pytest.fail('native observation'))
    try:
        yield template, observer.bind_root(), intake
    finally:
        assert observer.close()


def test_real_bounded_root_composes_v2_without_importing_or_changing_template(inputs):
    template, root, intake = inputs
    assert root.source == next(f.path for f in template.files if f.role == 'source')
    assert root.watch_folder == str(intake.resolve())
    spec = compose_watcher_spec(template, root)
    seal = spec.seal_document()
    assert seal['version'] == 2 and seal['watcher_start'] == root.binding.document()
    assert seal['outcome_id'] == 'watcher-exit-v1' and seal['stop_policy'] == 'wait'
    assert spec.files == template.files and spec.arguments == template.arguments
    assert dict(spec.environment) == dict(template.environment)
    assert template.watcher_start is None and template.outcome_id == 'exit-code-v1'
    assert [spec.outcome_mapper(code) for code in (0, 3, 4, 42)] == ['succeeded', 'failed', 'failed', 'failed']


def test_source_mismatch_or_unbound_source_refuses(inputs):
    template, root, _ = inputs
    for source in (None, Path('relative.py'), root.source.with_name('other.py')):
        with pytest.raises(JobRefused, match='WATCHER_PREVIEW_SOURCE_CHANGED'):
            compose_watcher_spec(template, replace(root, source=source))


@pytest.mark.parametrize('change', [
    {'arguments': ('-X', 'utf8', '-m', 'scripts.cbz_workflows')},
    {'outcome_id': 'other'}, {'stop_policy': 'terminate'},
])
def test_other_templates_are_not_promoted_to_watcher(inputs, change):
    template, root, _ = inputs
    with pytest.raises(JobRefused, match='INVALID_WATCHER_PREVIEW_INPUT'):
        compose_watcher_spec(replace(template, **change), root)


def test_already_bound_or_json_inputs_refuse(inputs):
    template, root, _ = inputs
    bound = compose_watcher_spec(template, root)
    for candidate, evidence in ((bound, root), (template, {}), ({}, root),
                                (template, replace(root, binding='forged'))):
        with pytest.raises(JobRefused, match='INVALID_WATCHER_PREVIEW_INPUT'):
            compose_watcher_spec(candidate, evidence)


def test_changed_source_bytes_still_fail_final_file_validation(inputs):
    template, root, _ = inputs
    spec = compose_watcher_spec(template, root)
    command = dict(tool_id='watcher', kind='service', readonly=False, dry_run=False,
                   effects=['service'], seal=spec.seal_document())
    spec.validate(command)
    source = root.source
    before = source.stat()
    source.write_bytes(source.read_bytes().replace(b'imported', b'tampered'))
    os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert source.stat().st_size == before.st_size
    with pytest.raises(JobRefused, match='LAUNCH_INPUT_CHANGED:source'):
        spec.validate(command)


def test_new_physical_root_changes_seal_even_when_source_bytes_stay_equal(inputs):
    template, root, intake = inputs
    first = compose_watcher_spec(template, root).seal_document()
    intake.rename(intake.with_name('saved'))
    intake.mkdir()
    observer = WatcherObserver(source=root.source,
                               operation=lambda *a, **k: pytest.fail('native observation'))
    try:
        second_root = observer.bind_root()
        second = compose_watcher_spec(template, second_root).seal_document()
        assert first['files'] == second['files']
        assert first['watcher_start'] != second['watcher_start']
    finally:
        assert observer.close()


def test_composition_does_no_filesystem_work(inputs, monkeypatch):
    template, root, _ = inputs
    def forbidden(*args, **kwargs):
        pytest.fail('composition performed I/O')
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'open', forbidden)
        patch.setattr(Path, 'stat', forbidden)
        patch.setattr(Path, 'resolve', forbidden)
        spec = compose_watcher_spec(template, root)
    assert spec.watcher_start == root.binding


def test_default_source_filename_is_fixed_without_reading_default_source(inputs):
    from comic_automation.web.config import WATCHER_SOURCE
    from comic_automation.web.watcher_mutex import read_watch_root
    template, _, _ = inputs
    fixture_source = next(f.path for f in template.files if f.role == 'source')
    temporary = replace(read_watch_root(fixture_source), source=None)
    observer = WatcherObserver(root_reader=lambda source: temporary, root_recheck=lambda value: None,
                               operation=lambda *a, **k: pytest.fail('native observation'))
    try:
        assert observer.bind_root().source == WATCHER_SOURCE
    finally:
        assert observer.close()


def test_cwd_must_select_the_sealed_watcher_module(inputs):
    template, root, _ = inputs
    other = template.cwd / 'OtherRepo'
    (other / 'scripts').mkdir(parents=True)
    (other / 'scripts' / 'cbz_watcher.py').write_text('raise AssertionError("wrong module")')
    with pytest.raises(JobRefused, match='WATCHER_PREVIEW_SOURCE_CHANGED'):
        compose_watcher_spec(replace(template, cwd=other), root)


def test_contained_fixture_module_launch_executes_the_sealed_source(inputs):
    """A harmless temporary script, in the inherited Job Object; no real watcher."""
    import subprocess
    import sys
    template, root, _ = inputs
    (root.source.parent / '__init__.py').write_text('')
    root.source.write_text('print(__file__)\n')
    exe = Path(sys.executable)
    files = tuple(FileSeal(f.role, exe if f.role == 'interpreter' else f.path,
                           hashlib.sha256((exe if f.role == 'interpreter' else f.path).read_bytes()).hexdigest())
                  for f in template.files)
    template = replace(template, executable=exe, files=files,
                       environment={'PYTHONUTF8': '1', 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONNOUSERSITE': '1'})
    spec = compose_watcher_spec(template, root)
    spec.validate(dict(tool_id='watcher', kind='service', readonly=False, dry_run=False,
                       effects=['service'], seal=spec.seal_document()))
    result = subprocess.run([str(spec.executable), *spec.arguments], cwd=spec.cwd,
                            env=dict(spec.environment), capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert Path(result.stdout.strip()) == root.source


def test_config_and_observer_share_the_default_source_without_reading_it(inputs, monkeypatch):
    from comic_automation.web import config, watcher_observer
    seen = []
    def fake_read(path):
        seen.append(path)
        assert path == config.WATCHER_SOURCE
        return b'WATCH_FOLDER = "fixture-only"'
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'read_bytes', fake_read)
        assert config.watcher_watch_folder() == 'fixture-only'
    assert seen == [watcher_observer.WATCHER_SOURCE]
