"""Pure browser tail state under large output, replay and 64-bit metadata."""
import base64
from pathlib import Path
import shutil
import subprocess

import pytest

MODULE = Path(__file__).resolve().parents[2] / "comic_automation/web/static/js/log_model.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")


@pytest.mark.parametrize("case", [
    """
    const m=new LogModel(job); const text='x'.repeat(65536); let end=0n;
    for(let i=0;i<800;i++) {
      const from=end.toString(); end+=65536n;
      m.record({type:'line',from,to:end.toString(),text});
      assert(m.length<=MAX_TAIL_CHARS); assert(m.parts.length<=MAX_TAIL_PARTS+257);
    }
    assert.equal(end,52428800n); assert.equal(m.cursor,end.toString());
    assert.equal(m.text.length,MAX_TAIL_CHARS); assert(m.trimmed);
    const resumed=new LogModel(job,m.snapshot()); assert.equal(resumed.text,m.text);
    assert.equal(resumed.cursor,m.cursor);
    """,
    """
    const m=new LogModel(job);
    for(let i=0;i<10000;i++) m.record({type:'line',from:String(i),to:String(i+1),text:'x'});
    assert(m.parts.length-m.head<=MAX_TAIL_PARTS); assert.equal(m.text.length,MAX_TAIL_PARTS);
    const before=m.snapshot();
    assert.equal(m.record({type:'line',from:'9999',to:'10000',text:'duplicate'}),false);
    assert.deepEqual(m.snapshot(),before);
    assert.throws(()=>m.record({type:'line',from:'10001',to:'10002',text:'jump'}),/contiguous/);
    assert.equal(m.cursor,'10000');
    """,
    """
    const m=new LogModel(job,{jobId:job.job_id,nonce:job.nonce,cursor:'9007199254740993',text:'old',trimmed:false});
    m.record({type:'gap',from:m.cursor,to:'9007199254740995',reason:'retention'});
    assert(m.text.includes('unavailable: retention')); assert.equal(m.cursor,'9007199254740995');
    assert(m.acceptState({...job,state_version:'9007199254740994'}));
    assert.equal(m.acceptState({...job,state_version:'9007199254740993'}),false);
    assert(m.acceptProgress({generation:'9007199254740994'}));
    assert.equal(m.acceptProgress({generation:'9007199254740993'}),false);
    assert.equal(m.cursor,'9007199254740995');
    assert.throws(()=>m.acceptState({...job,nonce:'wrong',state_version:'9007199254740996'}),/identity/);
    """,
    """
    const m=new LogModel(job,{jobId:job.job_id,nonce:'other',cursor:'10',text:'foreign',trimmed:false});
    assert.equal(m.cursor,'0'); assert.equal(m.text,'');
    const bad=new LogModel(job,{jobId:job.job_id,nonce:job.nonce,cursor:'01',text:'bad',trimmed:false});
    assert.equal(bad.cursor,'0'); assert.equal(bad.text,'');
    for(const cursor of ['01','-1','9223372036854775808',9007199254740993]) assert.throws(()=>offset(cursor));
    """,
])
def test_bounded_log_model(case):
    source = base64.b64encode(MODULE.read_bytes()).decode()
    script = ("import assert from 'node:assert/strict';\n"
              f"const {{LogModel,offset,MAX_TAIL_CHARS,MAX_TAIL_PARTS}}=await import('data:text/javascript;base64,{source}');\n"
              "const job={job_id:'job',nonce:'0'.repeat(32)};\n" + case)
    # Hosted Windows full-suite runs can exhaust 20s starting/running Node
    # (PR #225 CI); retain a finite hang bound without treating cold-process
    # scheduling as a decoder/model performance contract. Assertions stay exact.
    result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script],
                            capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert result.returncode == 0, result.stderr
