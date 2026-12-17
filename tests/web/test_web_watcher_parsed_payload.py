"""Fresh parser projection over temporary sources; no watcher main or live paths."""
import hashlib
import json
import os
import subprocess
import sys

import pytest

from comic_automation.web import watcher_defaults as h
from test_web_watcher_registry_construction import fixture  # noqa: F401

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows temporary-root fixture')


def invoke(fixture, arguments, *, expected=None, active=()):
    reg, _, source, *_ = fixture
    digest = expected or hashlib.sha256(source.read_bytes()).hexdigest()
    return subprocess.run([sys.executable, '-X', 'utf8', '-m',
        'comic_automation.web.watcher_defaults', '--source-sha256', digest,
        '--arguments-json', json.dumps(arguments), '--active', *active],
        cwd=source.parent.parent, env=reg.environment(reg.interpreter()),
        capture_output=True, timeout=30)


@pytest.mark.parametrize('arguments', [[], ['--series-resolver'],
    ['--series-resolver', '--resolver-threshold', '0'],
    ['--ai-decensor', '--ai-decensor-model', 'mosaic', '--ai-decensor-model', 'black_bars']])
def test_fresh_real_parser_returns_only_exposed_typed_values(fixture, arguments):
    run = invoke(fixture, arguments)
    assert run.returncode == 0 and not run.stderr
    values = h.checked_parsed(json.loads(run.stdout))
    assert set(values) == set(h.PARSED_KEYS)
    assert values['series_resolver'] is ('--series-resolver' in arguments)
    assert values['ai_decensor'] is ('--ai-decensor' in arguments)
    if '--resolver-threshold' in arguments:
        assert values['resolver_threshold'] == 0.0
    if '--ai-decensor-model' in arguments:
        assert values['ai_decensor_models'] == ['mosaic', 'black_bars']
    assert 'stop_file' not in values and 'processing_root' not in values


@pytest.mark.parametrize('arguments', [['--bogus'], ['--resolver-threshold', 'nan'],
    ['--resolver-threshold','2'], ['--ai-decensor-model','bogus'], [1], ['x\0y'], ['x']*129])
def test_bad_argv_refuses_with_no_object(fixture, arguments):
    run = invoke(fixture, arguments)
    assert run.returncode != 0 and not run.stdout and not run.stderr


def test_source_hash_mismatch_refuses_before_execution(fixture):
    source = fixture[2]
    marker = source.parent/'executed'
    source.write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()\n"+source.read_text())
    run = invoke(fixture, [], expected='0'*64)
    assert run.returncode != 0 and not run.stdout and not marker.exists()


def test_modes_cannot_be_mixed(fixture):
    run = invoke(fixture, [], active=['resolver_comix_root'])
    assert run.returncode == 41 and not run.stdout
