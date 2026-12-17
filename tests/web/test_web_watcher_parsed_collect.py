"""Strict parsed-mode wire/ownership guards; native cases use temporary roots."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
import time

import pytest

from comic_automation.web import watcher_parsed_collect as c, watcher_observer as w
from comic_automation.web.jobs import win32
from test_web_watcher_collect import Process
from test_web_watcher_payload_validation import VALID
from test_web_watcher_registry_construction import fixture  # noqa: F401

DIGEST = 'a'*64
WIRE = json.dumps(VALID).encode()


def collect(process, **kwargs):
    return c.collect_parsed(Path(sys.executable), {}, Path.cwd(), DIGEST, [],
        time.monotonic()+2, threading.Event(), launch=lambda: process, **kwargs)


@pytest.mark.parametrize('wire', [b'', b'null', b'[]', b'{}', b'\xff', WIRE+b'{}',
    WIRE[:-1]+b',"series_resolver":true}', b'['*1100+b']'*1100])
def test_invalid_or_duplicate_object_refuses_after_cleanup(wire):
    process = Process(wire)
    with pytest.raises(c.ParsedRefused, match='^parsed_invalid$'):
        collect(process)
    assert process.closed


@pytest.mark.parametrize('key,value', [('extra', None), ('series_resolver',1),
    ('resolver_threshold',True), ('ai_decensor_models',['bogus']), ('resolver_comix_root','x\0y')])
def test_parent_revalidates_child_values(key,value):
    obj=copy.deepcopy(VALID); obj[key]=value
    process=Process(json.dumps(obj).encode())
    with pytest.raises(c.ParsedRefused, match='^parsed_invalid$'):
        collect(process)
    assert process.closed


def test_exact_object_requires_successful_exit():
    process=Process(WIRE,code=42)
    with pytest.raises(c.ParsedRefused,match='^parsed_failed$'):
        collect(process)
    assert process.closed


def test_transport_preserves_duplicates_for_later_schema_canonicalisation():
    obj=copy.deepcopy(VALID); obj['ai_decensor_models']=['mosaic','mosaic']
    process=Process(json.dumps(obj).encode())
    assert collect(process)==obj and process.closed


def test_output_cap_kills_and_settles_owned_process():
    process=Process(b'x'*(c.MAX_BYTES+4096),active=1,code=None)
    with pytest.raises(c.ParsedRefused,match='^parsed_output_limit$'):
        collect(process)
    assert process.killed and process.closed


@pytest.mark.parametrize('field,value', [('interpreter',Path('relative.exe')),
    ('cwd',Path('relative')), ('expected','bad'), ('arguments',['--series-resolver']*129),
    ('arguments',['x\0y'])])
def test_invalid_trusted_inputs_never_launch(monkeypatch,field,value):
    args=dict(interpreter=Path(sys.executable),environment={},cwd=Path.cwd(),expected=DIGEST,
              arguments=[],deadline=time.monotonic()+1,cancelled=threading.Event())
    args[field]=value
    monkeypatch.setattr(c,'_launch',lambda *a:pytest.fail('invalid birth'))
    with pytest.raises(c.ParsedRefused,match='^parsed_input_invalid$'):
        c.collect_parsed(**args)


@pytest.mark.parametrize('cancel',[False,True])
def test_final_deadline_and_cancellation_are_rechecked(monkeypatch,cancel):
    cancelled=threading.Event()
    def capture(*a,**k):
        if cancel:cancelled.set()
        return WIRE
    monkeypatch.setattr(c,'_collect_output',capture)
    with pytest.raises(c.ParsedRefused,match='^parsed_timeout$'):
        c.collect_parsed(Path(sys.executable),{},Path.cwd(),DIGEST,[],1,cancelled,
                         clock=lambda:0 if cancel else 1)


def test_fixed_launch_uses_sealed_dependencies_and_snapshots_argv(monkeypatch):
    calls=[]
    fixed_launch=c._launch
    def launched(*args):
        calls.append(args); return Process(WIRE)
    monkeypatch.setattr(c,'_launch',launched)
    arguments=['--series-resolver']
    c.collect_parsed(Path(sys.executable),{},Path.cwd(),DIGEST,arguments,
                     time.monotonic()+2,threading.Event())
    assert calls[0][4]==arguments and calls[0][4] is not arguments
    native=[]
    monkeypatch.setattr(win32,'launch',lambda *a,**k:native.append((a,k)))
    env={'PYTHONUTF8':'1'}
    fixed_launch(Path(sys.executable),env,Path.cwd(),DIGEST,arguments)
    args,kw=native[0]
    assert args[2]==['-X','utf8','-m','comic_automation.web.watcher_defaults',
        '--source-sha256',DIGEST,'--arguments-json',json.dumps(arguments)]
    assert kw=={'cwd':Path.cwd(),'environment':env} and kw['environment'] is not env


def test_unsettled_cleanup_keeps_the_common_worker(monkeypatch):
    entered,release=threading.Event(),threading.Event()
    clock=[0.0]
    class HeldClose(Process):
        def close(self):
            entered.set()
            if not release.is_set():raise OSError('fixture')
            super().close()
    process=HeldClose(WIRE)
    obs=w.WatcherObserver(clock=lambda:clock[0],budget=.05)
    start=threading.Thread.start
    def started(thread):
        start(thread)
        if thread.name=='watcher-observation':
            assert entered.wait(10)
            clock[0]=1.0
    monkeypatch.setattr(threading.Thread,'start',started)
    try:
        with pytest.raises(w.FreshObservationRefused,match='observation_timeout'):
            obs._prepare_registry(lambda end,cancel:c.collect_parsed(Path(sys.executable),{},
                Path.cwd(),DIGEST,[],end,cancel,launch=lambda:process,clock=lambda:clock[0]))
        with pytest.raises(w.FreshObservationRefused,match='observation_in_progress'):
            obs._prepare_registry(lambda *a:pytest.fail('replacement worker'))
        assert obs.close(0) is False and not process.closed and obs._cache is None
    finally:
        release.set();obs.wait_closed()
    assert process.closed


@pytest.mark.skipif(os.name!='nt',reason='Windows native helper and temporary-root fixture')
@pytest.mark.parametrize('mode',['normal','exit_zero','hang'])
def test_native_parsed_helper_settles_its_owned_job(fixture,monkeypatch,mode):
    reg,obs,source,*_=fixture
    if mode=='exit_zero':source.write_text('raise SystemExit(0)')
    if mode=='hang':source.write_text("import subprocess,sys,time\nsubprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])\ntime.sleep(60)\n")
    captured=[]; native=win32.launch
    def launch(job,*args,**kw):
        process=native(job,*args,**kw);captured.append((job,process.identity));return process
    monkeypatch.setattr(win32,'launch',launch)
    def invoke():
        return c.collect_parsed(reg.interpreter(),reg.environment(reg.interpreter()),source.parent.parent,
            hashlib.sha256(source.read_bytes()).hexdigest(),['--series-resolver'],
            time.monotonic()+(.5 if mode=='hang' else 5),threading.Event())
    if mode=='normal':assert invoke()['series_resolver'] is True
    else:
        with pytest.raises(c.ParsedRefused,match='parsed_timeout' if mode=='hang' else 'parsed_invalid'):
            invoke()
    job,identity=captured[0]
    assert win32.observe_process(identity).state=='gone'
    assert win32.observe_job(job,identity.session_id).state=='absent'
