"""Owned fixture helpers only: bounded bytes, termination, reaping and EOF."""
import io
import json
import os
from pathlib import Path
import sys
import threading
import time

import pytest

from comic_automation.web import watcher_collect as w
from comic_automation.web.jobs import win32


class Process:
    """Controllable native adapter, no PID or OS process involved."""
    def __init__(self, data=b'{"complete":true,"rows":[]}', active=0, code=0):
        self.stdout = io.BytesIO(data)
        self.active, self.code = active, code
        self.killed = self.closed = False

    def active_processes(self): return self.active
    def wait_root(self, timeout): return self.code
    def terminate(self): self.killed = True; self.active = 0; self.code = 1
    def close(self): self.closed = True; self.stdout.close()


def test_complete_output_requires_success_and_closes_all_resources():
    process = Process()
    assert w.collect_scan(time.monotonic()+1, threading.Event(), launch=lambda: process).kind == 'clear'
    assert process.closed and not process.killed


def test_launch_preserves_only_required_platform_environment(monkeypatch):
    calls=[]
    monkeypatch.setenv('SystemDrive','C:')
    monkeypatch.setenv('EXAMPLE_API_SECRET','do-not-inherit')
    def launch(*args,**kwargs):
        calls.append((args,kwargs)); return 'owned-fixture'
    monkeypatch.setattr(win32,'launch',launch)
    assert w._launch()=='owned-fixture'
    args,kwargs=calls[0]
    assert kwargs['environment']['SYSTEMDRIVE']=='C:'
    assert set(kwargs['environment']) <= {'SYSTEMROOT','SYSTEMDRIVE','WINDIR','TEMP','TMP','PATH'}
    assert 'EXAMPLE_API_SECRET' not in kwargs['environment']
    assert args[2][:2]==['-NoProfile','-NonInteractive']
    assert args[2][-1]==w.CIM_SCRIPT


def test_missing_systemdrive_is_derived_from_the_fixed_windows_root(monkeypatch):
    monkeypatch.delenv('SystemDrive',raising=False)
    monkeypatch.setenv('SystemRoot',r'C:\Windows')
    calls=[]
    monkeypatch.setattr(win32,'launch',lambda *a,**kw:calls.append(kw))
    w._launch()
    assert calls[0]['environment']['SYSTEMDRIVE']=='C:'


@pytest.mark.parametrize('code,reason', [(41,'scan_row_limit'),(42,'scan_command_line_limit'),
                                       (43,'snapshot_too_large'),(1,'scan_failed')])
def test_helper_exit_reasons_are_fixed_and_path_free(code,reason):
    process=Process(b'incomplete wire',code=code)
    result=w.collect_scan(time.monotonic()+1,threading.Event(),launch=lambda:process)
    assert result.kind=='unknown' and result.reason==reason and process.closed


def test_unreadable_candidate_uses_the_parsers_specific_reason():
    wire=json.dumps({'complete':True,'rows':[{'pid':7,'image':'python.exe','command_line':None}]}).encode()
    process=Process(wire)
    result=w.collect_scan(time.monotonic()+1,threading.Event(),launch=lambda:process)
    assert result.reason=='candidate_command_line_unavailable'


@pytest.mark.parametrize('data,code', [(b'{',0),(b'{"complete":false,"rows":[]}',0),
                                      (b'{"complete":true,"rows":[]}',1)])
def test_incomplete_malformed_or_failed_collection_is_unknown(data, code):
    process = Process(data, code=code)
    assert w.collect_scan(time.monotonic()+1, threading.Event(), launch=lambda: process).kind == 'unknown'
    assert process.closed


def test_overflow_is_capped_and_terminates_only_the_owned_helper():
    process = Process(b'x'*(w.MAX_BYTES+4096), active=1, code=None)
    result = w.collect_scan(time.monotonic()+1, threading.Event(), launch=lambda: process)
    assert result.kind == 'unknown' and result.reason=='snapshot_too_large'
    assert process.killed and process.closed


def test_timeout_with_descendants_kills_and_reaps_before_close():
    process = Process(active=1, code=0)
    result = w.collect_scan(time.monotonic()+.03, threading.Event(), launch=lambda: process)
    assert result.kind == 'unknown' and result.reason=='observation_timeout'
    assert process.killed and process.closed


def test_timed_out_owned_job_is_terminated_before_natural_exit():
    class EventuallyExits(Process):
        def __init__(self):
            super().__init__(active=1,code=0)
            self.polls=0
        def active_processes(self):
            self.polls+=1
            if self.polls>=15:
                self.active=0
            return self.active
    process=EventuallyExits()
    result=w.collect_scan(time.monotonic()+.02,threading.Event(),launch=lambda:process)
    assert result.kind=='unknown' and process.killed and process.closed
    assert process.polls<15


def test_expired_or_cancelled_scan_never_launches_a_helper():
    def forbidden(): raise AssertionError('late native birth')
    assert w.collect_scan(0, threading.Event(), launch=forbidden).kind == 'unknown'
    cancel = threading.Event(); cancel.set()
    assert w.collect_scan(time.monotonic()+1, cancel, launch=forbidden).kind == 'unknown'


def test_retained_output_is_bounded_even_if_the_pipe_keeps_producing():
    capture = w._Capture(io.BytesIO(b'x'*(w.MAX_BYTES*2)))
    capture.thread.start(); capture.thread.join(2)
    assert capture.done.is_set() and capture.bad.is_set()
    assert len(capture.data) == w.MAX_BYTES


def test_native_close_failure_is_retried_before_worker_can_be_reused():
    class RetryClose(Process):
        closes=0
        def close(self):
            self.closes+=1
            if self.closes==1:
                raise OSError('private path')
            super().close()
    process=RetryClose()
    assert w.collect_scan(time.monotonic()+1,threading.Event(),launch=lambda:process).kind=='clear'
    assert process.closed and process.closes==2


def test_reader_start_failure_still_kills_and_reaps_the_owned_helper(monkeypatch):
    real_capture=w._Capture
    process=Process(active=1,code=None)
    def broken_capture(stream):
        capture=real_capture(stream)
        def fail(): raise RuntimeError('reader birth refused')
        monkeypatch.setattr(capture.thread,'start',fail)
        return capture
    monkeypatch.setattr(w,'_Capture',broken_capture)
    with pytest.raises(RuntimeError,match='reader birth refused'):
        w.collect_scan(time.monotonic()+1,threading.Event(),launch=lambda:process)
    assert process.killed and process.closed and process.active==0


@pytest.mark.skipif(os.name != 'nt', reason='Windows JOB_LIST fixture')
@pytest.mark.parametrize('hanging', [False, True])
def test_native_fixture_is_contained_and_timeout_removes_its_job(hanging):
    job_id = '01AAAAAAAAAAAAAAAAAAAAAAAA'
    script = ('import subprocess,sys,time;'
              'subprocess.Popen([sys.executable,"-c","import time;time.sleep(60)"]);time.sleep(60)') if hanging else (
              'print(\'{"complete":true,"rows":[]}\')')
    process = win32.launch(job_id, Path(sys.executable).resolve(), ['-E','-s','-c',script],
                          cwd=Path(__file__).resolve().parents[2],
                          environment={'SYSTEMROOT':os.environ['SYSTEMROOT']})
    identity = process.identity
    result = w.collect_scan(time.monotonic()+(.7 if hanging else 5), threading.Event(), launch=lambda:process)
    assert result.kind == ('unknown' if hanging else 'clear')
    assert win32.observe_process(identity).state == 'gone'
    assert win32.observe_job(job_id, identity.session_id).state == 'absent'
