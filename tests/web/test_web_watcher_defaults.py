"""Fresh contained test children use only synthetic watcher/config/log files."""
import hashlib
import json
import os
from pathlib import Path
import py_compile
import subprocess
import sys

import pytest

from comic_automation.web import watcher_defaults as helper

BODY = """
import argparse, logging, os
from pathlib import Path
from logging.handlers import RotatingFileHandler as _RotatingFileHandler
LOG_FILE = Path(__file__).parents[1] / 'Logs' / 'watcher.log'
LOG_FILE.parent.mkdir(exist_ok=True)
logging.basicConfig(handlers=[_RotatingFileHandler(LOG_FILE), logging.StreamHandler()])
print('import noise must not escape')
WATCH_FOLDER = 'unused'
def main():
    raise AssertionError('never call watcher main')
def build_argument_parser():
    p = argparse.ArgumentParser()
    p.add_argument('--resolver-comix-root', type=Path, default=Path('C:/fixture/first'))
    p.add_argument('--resolver-manga-root', type=Path, default=Path('C:/fixture/manga'))
    p.add_argument('--resolver-quarantine-root', default=None)
    p.add_argument('--ai-decensor-archive-dir', type=Path,
                   default=Path(os.environ.get('CBZ_FIXTURE_ROOT', 'C:/fixture/archive')))
    return p
if __name__ == '__main__':
    main()
"""


@pytest.fixture
def fixture(tmp_path):
    for name in ('comic_automation', 'comic_automation/web', 'scripts'):
        directory = tmp_path / name
        directory.mkdir(exist_ok=True)
        (directory / '__init__.py').write_text('')
    (tmp_path / 'comic_automation/web/watcher_defaults.py').write_bytes(Path(helper.__file__).read_bytes())
    source = tmp_path / 'scripts/cbz_watcher.py'
    source.write_text(BODY, encoding='utf-8')
    return tmp_path, source


def run(fixture, keys, *, expected=None, env=None, wrapper=None):
    root, source = fixture
    digest = expected if expected is not None else hashlib.sha256(source.read_bytes()).hexdigest()
    # Test children inherit the harness Job Object; no detached/breakaway flag.
    environment = {k: v for k, v in os.environ.items()
                   if not k.upper().startswith(('CBZ_', 'PYTHON'))}
    environment.update(PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1')
    environment.update(env or {})
    command = [sys.executable, '-X', 'utf8']
    command += ['-m', 'comic_automation.web.watcher_defaults'] if wrapper is None else ['-c', wrapper]
    command += ['--source-sha256', digest, '--active', *keys]
    return subprocess.run(command, cwd=root, env=environment,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)


def test_selected_path_defaults_are_fresh_and_logging_never_opens_file(fixture):
    result = run(fixture, ['resolver_comix_root', 'resolver_quarantine_root'])
    assert result.returncode == 0 and result.stderr == b''
    assert json.loads(result.stdout) == {'resolver_comix_root': str(Path('C:/fixture/first')),
                                       'resolver_quarantine_root': None}
    assert (fixture[0] / 'Logs').is_dir()       # explicitly accepted directory side effect
    assert not (fixture[0] / 'Logs/watcher.log').exists()
    assert b'import noise' not in result.stdout


def test_existing_log_bytes_and_file_opens_are_untouched(fixture):
    path = fixture[0] / 'Logs/watcher.log'
    path.parent.mkdir()
    path.write_bytes(b'live fixture log')
    # Guard the exact temporary log through Python's audit hook. This fails
    # before any file open if the helper's null-handler substitution regresses.
    wrapper = """
import sys, pathlib, runpy
target = pathlib.Path.cwd() / 'Logs' / 'watcher.log'
def audit(event, args):
    if event == 'open' and isinstance(args[0], (str, bytes)):
        if pathlib.Path(args[0]) == target:
            raise RuntimeError('log open forbidden')
sys.addaudithook(audit)
sys.argv = ['watcher-defaults', *sys.argv[1:]]
runpy.run_module('comic_automation.web.watcher_defaults', run_name='__main__')
"""
    result = run(fixture, [], wrapper=wrapper)
    assert result.returncode == 0 and result.stdout == b'{}'
    assert path.read_bytes() == b'live fixture log'


def test_canonical_module_name_never_calls_main_and_only_active_keys_are_returned(fixture):
    result = run(fixture, [])
    assert result.returncode == 0 and json.loads(result.stdout) == {}
    assert not (fixture[0] / 'Logs/watcher.log').exists()


def test_process_environment_not_parent_import_cache_controls_defaults(fixture):
    first = run(fixture, ['ai_decensor_archive_dir'], env={'CBZ_FIXTURE_ROOT': 'C:/first'})
    second = run(fixture, ['ai_decensor_archive_dir'])
    assert json.loads(first.stdout)['ai_decensor_archive_dir'] == str(Path('C:/first'))
    assert json.loads(second.stdout)['ai_decensor_archive_dir'] == str(Path('C:/fixture/archive'))


def test_checked_source_bytes_override_same_size_mtime_bytecode(fixture):
    root, source = fixture
    py_compile.compile(str(source), doraise=True)
    stat = source.stat()
    data = source.read_bytes().replace(b'fixture/first', b'fixture/later')
    source.write_bytes(data)
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert len(data) == stat.st_size
    result = run(fixture, ['resolver_comix_root'])
    assert result.returncode == 0
    assert json.loads(result.stdout)['resolver_comix_root'] == str(Path('C:/fixture/later'))


def test_wrong_hash_refuses_before_import_or_directory_creation(fixture):
    result = run(fixture, [], expected='0' * 64)
    assert result.returncode == 42 and result.stdout == b'' and result.stderr == b''
    assert not (fixture[0] / 'Logs').exists()


@pytest.mark.parametrize('tail', [
    "\ndef build_argument_parser(): raise RuntimeError('private detail')\n",
    "\nraise RuntimeError('private import detail')\n",
    "\ndef build_argument_parser():\n p=argparse.ArgumentParser(); p.set_defaults(resolver_comix_root=17); return p\n",
    "\ndef build_argument_parser():\n p=argparse.ArgumentParser(); p.set_defaults(resolver_comix_root='x'*8193); return p\n",
])
def test_bad_factory_or_active_default_refuses_without_raw_output(fixture, tail):
    with fixture[1].open('a', encoding='utf-8') as stream:
        stream.write(tail)
    result = run(fixture, ['resolver_comix_root'])
    assert result.returncode == 42 and result.stdout == b'' and result.stderr == b''


def test_duplicate_or_unknown_key_never_imports_watcher(fixture):
    duplicate = run(fixture, ['resolver_comix_root'] * 2)
    unknown = run(fixture, ['watch_folder'])
    assert duplicate.returncode == 41 and duplicate.stdout == b''
    assert unknown.returncode != 0 and unknown.stdout == b''
    assert not (fixture[0] / 'Logs').exists()


def test_source_edit_during_import_refuses(fixture):
    with fixture[1].open('a', encoding='utf-8') as stream:
        stream.write("\nPath(__file__).write_text(Path(__file__).read_text() + '# changed')\n")
    result = run(fixture, [])
    assert result.returncode == 42 and result.stdout == b''


def test_wire_size_is_bounded_even_when_character_lengths_are_valid(fixture):
    with fixture[1].open('a', encoding='utf-8') as stream:
        stream.write("\ndef build_argument_parser():\n p=argparse.ArgumentParser(); "
                     f"p.set_defaults(**{{k:'漢'*8192 for k in {helper.PATH_KEYS!r}}}); return p\n")
    result = run(fixture, list(helper.PATH_KEYS))
    assert result.returncode == 43 and result.stdout == b''


def test_decoy_package_origin_is_refused_before_executing_entry(fixture):
    root, source = fixture
    decoy = root / 'decoy'
    (decoy / 'scripts').mkdir(parents=True)
    (decoy / 'scripts/__init__.py').write_text('')
    (decoy / 'scripts/cbz_watcher.py').write_text("raise AssertionError('decoy must not execute')")
    wrapper = ("import sys,runpy;sys.path.insert(0," + repr(str(decoy)) + ");"
               "sys.argv=['defaults',*sys.argv[1:]];"
               "runpy.run_module('comic_automation.web.watcher_defaults',run_name='__main__')")
    result = run(fixture, [], wrapper=wrapper)
    assert result.returncode == 42 and result.stdout == b''
    assert not (root / 'Logs').exists() and not (decoy / 'Logs').exists()
