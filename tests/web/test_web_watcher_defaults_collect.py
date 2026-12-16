"""Owned parser transport: exact protocol and native/reader cleanup."""
import json
import os
from pathlib import Path
import sys
import threading
import time

import pytest

from comic_automation.web import watcher_defaults_collect as c, watcher_observer as w
from comic_automation.web.jobs import win32
from comic_automation.web.launch_registry import LaunchRegistry
from test_web_watcher_collect import Process
from test_web_watcher_defaults import fixture  # noqa: F401

KEY = 'resolver_comix_root'
DIGEST = 'a' * 64


def collect(process, *, active=(KEY,), deadline=None, cancelled=None):
    return c.collect_defaults(Path(sys.executable), {}, Path.cwd(), DIGEST, active,
        time.monotonic()+2 if deadline is None else deadline,
        threading.Event() if cancelled is None else cancelled, launch=lambda: process)


@pytest.mark.parametrize('wire', [b'', b' ', b'null', b'[]', b'{}',
    b'{"resolver_comix_root":null}{}', b'{"resolver_comix_root":null,"other":null}',
    b'{"resolver_comix_root":null,"resolver_comix_root":null}',
    b'{"resolver_comix_root":false}', b'{"resolver_comix_root":3}',
    b'{"resolver_comix_root":"\\u0000"}', b'\xff'])
def test_exit_zero_without_exact_object_is_not_success(wire):
    process = Process(wire)
    with pytest.raises(c.DefaultsRefused, match='^defaults_invalid$'):
        collect(process)
    assert process.closed


@pytest.mark.parametrize('value', [None, r'C:\fixture'])
def test_exact_requested_keys_are_accepted_after_exit_eof_and_job_zero(value):
    process = Process(json.dumps({KEY: value}).encode())
    assert collect(process) == {KEY: value}
    assert process.closed


def test_successful_json_does_not_override_nonzero_exit():
    process = Process(b'{"resolver_comix_root":null}', code=42)
    with pytest.raises(c.DefaultsRefused, match='^defaults_failed$'):
        collect(process)
    assert process.closed


def test_empty_active_set_requires_an_empty_object_not_empty_output():
    assert collect(Process(b'{}'), active=()) == {}
    with pytest.raises(c.DefaultsRefused):
        collect(Process(b''), active=())


def test_parent_cap_is_smaller_than_the_cim_limit():
    process = Process(b'x'*(c.MAX_BYTES+4096), active=1, code=None)
    with pytest.raises(c.DefaultsRefused, match='^defaults_output_limit$'):
        collect(process)
    assert process.killed and process.closed


def test_cancelled_or_expired_does_not_launch(monkeypatch):
    monkeypatch.setattr(c, '_launch', lambda *a: pytest.fail('late birth'))
    cancelled = threading.Event(); cancelled.set()
    for end, cancel in ((0, threading.Event()), (time.monotonic()+1, cancelled)):
        with pytest.raises(c.DefaultsRefused, match='^defaults_timeout$'):
            c.collect_defaults(Path(sys.executable), {}, Path.cwd(), DIGEST, (), end, cancel)


@pytest.mark.parametrize('field,value', [
    ('interpreter', Path('relative-python.exe')), ('interpreter', sys.executable),
    ('cwd', Path('relative-repo')), ('cwd', str(Path.cwd())),
    ('expected', 'A'*64), ('expected', None),
    ('active', (KEY, KEY)), ('active', ('unknown',)), ('active', (1,)),
])
def test_untrusted_transport_inputs_refuse_before_birth(monkeypatch, field, value):
    inputs = dict(interpreter=Path(sys.executable), environment={}, cwd=Path.cwd(),
                  expected=DIGEST, active=(KEY,), deadline=time.monotonic()+2,
                  cancelled=threading.Event())
    inputs[field] = value
    monkeypatch.setattr(c, '_launch', lambda *a: pytest.fail('invalid helper birth'))
    with pytest.raises(c.DefaultsRefused, match='^defaults_input_invalid$'):
        c.collect_defaults(**inputs)


@pytest.mark.parametrize('cancel', [False, True])
def test_final_transport_deadline_and_cancel_are_rechecked(monkeypatch, cancel):
    # Isolate publication after capture/cleanup, without the caller's worker
    # clock gate masking a missing transport-side final check.
    cancelled = threading.Event()
    def captured(*a, **k):
        if cancel:
            cancelled.set()
        return b'{}'
    monkeypatch.setattr(c, '_collect_output', captured)
    with pytest.raises(c.DefaultsRefused, match='^defaults_timeout$'):
        c.collect_defaults(Path(sys.executable), {}, Path.cwd(), DIGEST, (),
                           1, cancelled, clock=lambda: 0 if cancel else 1)


def test_fixed_native_command_preserves_sealed_environment_cwd_and_utf8(monkeypatch):
    calls = []
    monkeypatch.setattr(win32, 'launch', lambda *a, **kw: calls.append((a, kw)))
    env = {'PYTHONUTF8': '1', 'SYSTEMROOT': r'C:\Windows'}
    c._launch(Path(sys.executable), env, Path.cwd(), DIGEST, (KEY,))
    args, kwargs = calls[0]
    assert args[1] == Path(sys.executable)
    assert args[2] == ['-X', 'utf8', '-m', 'comic_automation.web.watcher_defaults',
                       '--source-sha256', DIGEST, '--active', KEY]
    assert kwargs == {'cwd': Path.cwd(), 'environment': env}
    assert kwargs['environment'] is not env


def test_unsettled_handle_cleanup_retains_the_shared_worker(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    clock = [0.0]
    class HeldClose(Process):
        def close(self):
            entered.set()
            if not release.is_set(): raise OSError('fixture')
            super().close()
    process = HeldClose(b'{}')
    obs = w.WatcherObserver(operation=lambda *a, **kw: w.unknown(), clock=lambda: clock[0], budget=.05)
    original = threading.Thread.start
    def started(thread):
        original(thread)
        if thread.name == 'watcher-observation':
            assert entered.wait(2); clock[0] = 1.0
    monkeypatch.setattr(threading.Thread, 'start', started)
    try:
        with pytest.raises(w.FreshObservationRefused, match='observation_timeout'):
            obs._prepare_registry(lambda deadline, cancel: c.collect_defaults(
                Path(sys.executable), {}, Path.cwd(), DIGEST, (), deadline, cancel,
                launch=lambda: process, clock=lambda: clock[0]))
        with pytest.raises(w.FreshObservationRefused, match='observation_in_progress'):
            obs._prepare_registry(lambda *a: pytest.fail('replacement'))
        assert obs.get()['reason'] == 'observation_in_progress'
        assert obs.close(0) is False and not process.closed
    finally:
        release.set(); obs.wait_closed()
    assert process.closed and obs._cache is None


@pytest.mark.skipif(os.name != 'nt', reason='Windows JOB_LIST native helper')
@pytest.mark.parametrize('mode', ['normal', 'exit_zero', 'hang'])
def test_native_payload_and_failures_settle_owned_job(fixture, monkeypatch, mode):
    root, source = fixture
    if mode == 'exit_zero':
        source.write_text('raise SystemExit(0)')
    elif mode == 'hang':
        source.write_text("import subprocess,sys,time\n"
                          "subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])\n"
                          "time.sleep(60)\n")
    import hashlib
    captured = []
    native = win32.launch
    def launch(job_id, *args, **kwargs):
        process = native(job_id, *args, **kwargs)
        captured.append((job_id, process.identity))
        return process
    monkeypatch.setattr(win32, 'launch', launch)
    def invoke():
        return c.collect_defaults(Path(sys.executable), LaunchRegistry({}).environment(Path(sys.executable)),
            root, hashlib.sha256(source.read_bytes()).hexdigest(), (KEY,),
            time.monotonic()+(.5 if mode == 'hang' else 5), threading.Event())
    if mode == 'normal':
        assert invoke() == {KEY: str(Path('C:/fixture/first'))}
    else:
        with pytest.raises(c.DefaultsRefused, match='defaults_timeout' if mode == 'hang' else 'defaults_invalid'):
            invoke()
    job, identity = captured[0]
    assert win32.observe_process(identity).state == 'gone'
    assert win32.observe_job(job, identity.session_id).state == 'absent'
