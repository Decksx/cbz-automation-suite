"""Exercise the real browser module in Node, without downloading a browser."""
import base64
from pathlib import Path
import shutil
import subprocess

import pytest

MODULE = Path(__file__).resolve().parents[2] / "comic_automation/web/static/js/stream.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable; installed-browser acceptance remains required")


@pytest.mark.parametrize("case", [
    # Every byte boundary, including CRLF and raw multibyte UTF-8, preserves exact data.
    """
    const wire = enc.encode('event: log\\r\\nid: 9007199254740993\\r\\ndata: '
      + JSON.stringify({type:'line',from:'9007199254740992',to:'9007199254740993',text:'雪🙂'})+'\\r\\n\\r\\n');
    for (let width=1; width<=wire.length; width++) {
      const frames=[]; const d=new SSEDecoder(f=>frames.push(f));
      for(let i=0;i<wire.length;i+=width) d.push(wire.subarray(i,i+width));
      d.finish(); assert.equal(frames.length,1); assert.equal(frames[0].id,'9007199254740993');
      assert.equal(frames[0].data.text,'雪🙂');
    }
    """,
    """
    const frames=[]; const d=new SSEDecoder(f=>frames.push(f));
    d.push(enc.encode(': heartbeat\\n\\nevent: state\\ndata: {"state_version":"2"}\\n\\n'
      +'event: error\\ndata: {"code":"SESSION_EXPIRED"}\\n\\n')); d.finish();
    assert.deepEqual(frames.map(f=>[f.event,f.id]),[['state',null],['error',null]]);
    """,
    """
    for(const wire of ['event: state\\nid: 1\\ndata: {}\\n\\n',
      'event: log\\nid: 01\\ndata: {"type":"line","from":"0","to":"01"}\\n\\n',
      'event: log\\nid: 2\\ndata: {"type":"line","from":"0","to":"3"}\\n\\n',
      'event: state\\nevent: state\\ndata: {}\\n\\n']) {
      const seen=[];
      assert.throws(()=>new SSEDecoder(f=>seen.push(f)).push(enc.encode(wire)));
      assert.equal(seen.length,0);
    }
    """,
    """
    assert.throws(()=>new SSEDecoder(()=>{}).push(enc.encode('data: '+ 'x'.repeat(MAX_FRAME_BYTES))));
    assert.throws(()=>new SSEDecoder(()=>{}).push(enc.encode('event: state\\ndata: '
      + JSON.stringify({text:'雪'.repeat(200000)})+'\\n\\n')));
    assert.throws(()=>new SSEDecoder(()=>{}).push(enc.encode(('data: x\\n').repeat(9))));
    const d=new SSEDecoder(()=>assert.fail('partial frame delivered'));
    d.push(enc.encode('event: state\\ndata: {}\\n')); assert.throws(()=>d.finish());
    assert.throws(()=>new SSEDecoder(()=>{}).push(new Uint8Array([255])));
    """,
    """
    let cancelled=0; const c=new AbortController();
    const body=new ReadableStream({start(s){s.enqueue(enc.encode('event: state\\ndata: {'));},cancel(){cancelled++;}});
    const running=readEventStream(body,()=>assert.fail('partial event delivered'),{signal:c.signal});
    c.abort(); await running; assert.equal(cancelled,1); assert.equal(body.locked,false);
    """,
    """
    let cancelled=0;
    const body=new ReadableStream({start(s){s.enqueue(enc.encode('event: state\\ndata: {}\\n\\n'));},cancel(){cancelled++;}});
    await assert.rejects(readEventStream(body,()=>{throw new Error('render failed');}),/render failed/);
    assert.equal(cancelled,1); assert.equal(body.locked,false);
    """,
])
def test_stream_decoder_contract(case):
    source = base64.b64encode(MODULE.read_bytes()).decode()
    script = ("import assert from 'node:assert/strict';\n"
              f"const {{SSEDecoder,readEventStream,MAX_FRAME_BYTES}}=await import('data:text/javascript;base64,{source}');\n"
              "const enc=new TextEncoder();\n" + case)
    # Hosted Windows full-suite runs can exhaust 20s starting/running Node
    # (PR #225 CI); retain a finite hang bound without treating cold-process
    # scheduling as a decoder/model performance contract. Assertions stay exact.
    result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script],
                            capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert result.returncode == 0, result.stderr
