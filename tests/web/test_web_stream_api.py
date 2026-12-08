"""Fetch authentication, cursor fidelity and cancellation without a browser download."""
import base64
from pathlib import Path
import shutil
import subprocess

import pytest

MODULE = Path(__file__).resolve().parents[2] / "comic_automation/web/static/js/api.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")


@pytest.mark.parametrize("case", [
    """
    const c=new AbortController(); let options;
    globalThis.fetch=async(path,init)=>{options=init;return new Response('{"csrf_token":"csrf"}');};
    await loadSession(); await api('POST','/api/example',{hello:'world'},{signal:c.signal});
    assert.equal(options.headers['X-Session-Key'],'browser-key');
    assert.equal(options.headers['X-CSRF-Token'],'csrf');
    assert.equal(options.credentials,'same-origin'); assert.equal(options.signal,c.signal);
    assert.deepEqual(JSON.parse(options.body),{hello:'world'});
    assert.equal(location.hash,'#k=browser-key'); assert.equal(cleared,'/');
    """,
    """
    const c=new AbortController(); let options,requested;
    const expected=new ReadableStream({start(s){s.close();}});
    globalThis.fetch=async(path,init)=>{requested=path;options=init;
      return new Response(expected,{headers:{'Content-Type':'text/event-stream; charset=utf-8'}});};
    const body=await openLogStream('job/escape',{cursor:'9007199254740993',signal:c.signal});
    assert.equal(body,expected); assert.equal(requested,'/api/jobs/job%2Fescape/stream');
    assert.equal(options.headers['X-Session-Key'],'browser-key');
    assert.equal(options.headers['Last-Event-ID'],'9007199254740993');
    assert.equal(options.headers.Accept,'text/event-stream'); assert.equal(options.signal,c.signal);
    assert.equal(options.credentials,'same-origin');
    """,
    """
    globalThis.fetch=async()=>new Response('{"error":"SESSION_EXPIRED","message":"Relaunch"}',{status:401});
    await assert.rejects(openLogStream('job'),e=>e instanceof ApiError&&e.status===401&&e.code==='SESSION_EXPIRED');
    let cancelled=0;
    globalThis.fetch=async()=>new Response(new ReadableStream({cancel(){cancelled++;}}),{
      headers:{'Content-Type':'text/html'}});
    await assert.rejects(openLogStream('job'),e=>e.code==='INVALID_LOG_STREAM');
    assert.equal(cancelled,1);
    globalThis.fetch=()=>assert.fail('invalid cursor reached fetch');
    for(const cursor of ['01','-1','9223372036854775808',9007199254740993]) {
      await assert.rejects(openLogStream('job',{cursor}),/Invalid log cursor/);
    }
    """,
])
def test_stream_fetch_contract(case):
    source = base64.b64encode(MODULE.read_bytes()).decode()
    script = ("import assert from 'node:assert/strict';\n"
              "globalThis.location={hash:'#k=browser-key',pathname:'/',search:''};\n"
              "const values=new Map();globalThis.sessionStorage={setItem:(k,v)=>values.set(k,v),getItem:k=>values.get(k)};\n"
              "let cleared;globalThis.history={replaceState:(a,b,path)=>{cleared=path;}};\n"
              f"const {{api,openLogStream,loadSession,ApiError}}=await import('data:text/javascript;base64,{source}');\n"
              + case)
    result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script],
                            capture_output=True, text=True, timeout=20, encoding="utf-8")
    assert result.returncode == 0, result.stderr
