"""Preview encoding remains owned by the same bounded temporary-root worker."""
import json
import os
import threading

import pytest

from comic_automation.web import launch_registry as lr, watcher_defaults_collect as dc
from comic_automation.web.watcher_observer import FreshObservationRefused
from test_web_watcher_registry_construction import fixture  # noqa: F401

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows native helper and root identity')


def test_response_is_encoded_in_worker_and_matches_internal_seal(fixture, monkeypatch):
    reg, obs, source, schema, *_ = fixture
    encode = lr._json
    calls = []
    def encoded(value):
        calls.append(threading.current_thread().name)
        assert calls[-1] == 'watcher-observation'
        return encode(value)
    monkeypatch.setattr(lr, '_json', encoded)
    result = reg.preview_watcher({}, obs)
    dto = json.loads(result.response)
    assert set(dto) == {'seal_digest', 'display', 'dry_run', 'readonly', 'effects', 'stop', 'watch_folder'}
    assert dto['seal_digest'] == result.preview.seal_digest
    assert dto['display'] == result.preview.display
    assert dto['watch_folder'] == str(source.parents[2]/'intake')
    assert dto['stop'] == json.loads(schema.read_bytes())['stop']
    assert dto['effects'] == ['service'] and dto['dry_run'] is False and dto['readonly'] is False
    assert result.preview.request.seal['version'] == 2 and calls
    assert obs._cache is None
    # Decoding/digest verification here is test-only; future HTTP sends bytes.
    monkeypatch.setattr(lr, '_json', encode)
    assert lr.seal_digest(result.preview.request.seal) == result.preview.seal_digest


def test_root_is_rechecked_after_response_encoding(fixture, monkeypatch):
    reg, obs, *_ = fixture
    order = []
    encode, recheck = lr._json, obs.root_recheck
    monkeypatch.setattr(lr, '_json', lambda v: (order.append('encode'), encode(v))[1])
    def checked(root):
        order.append('root')
        return recheck(root)
    obs.root_recheck = checked
    reg.preview_watcher({}, obs)
    assert order[-1] == 'root' and 'encode' in order[:-1]


def test_encoding_stall_times_out_and_retains_worker_until_release(fixture, monkeypatch):
    reg, obs, _, _, defaults, _ = fixture
    obs.budget = .5
    monkeypatch.setattr(dc, 'collect_defaults', lambda *a, **k: {key: str(defaults[key]) for key in a[4]})
    entered, release = threading.Event(), threading.Event()
    encode = lr._json
    def held(value):
        entered.set()
        assert release.wait(10)
        return encode(value)
    monkeypatch.setattr(lr, '_json', held)
    try:
        with pytest.raises(FreshObservationRefused, match='observation_timeout'):
            reg.preview_watcher({}, obs)
        assert entered.is_set()
        with pytest.raises(FreshObservationRefused, match='observation_in_progress'):
            reg.preview_watcher({}, obs)
        assert obs._cache is None and obs.close(0) is False
    finally:
        release.set()
        obs.wait_closed()


def test_serialization_failure_is_fixed_not_raw_exception_text(fixture, monkeypatch):
    reg, obs, *_ = fixture
    def failed(value):
        raise OSError('fixture private path')
    monkeypatch.setattr(lr, '_json', failed)
    with pytest.raises(FreshObservationRefused, match='^watcher_preview_failed$'):
        reg.preview_watcher({}, obs)
