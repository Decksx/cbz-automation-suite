"""D4 restart witness: an inherited, contained fixture tool writes while HTTP is down."""
import hashlib
import json
import os
from pathlib import Path
import sys
import time

import pytest


from comic_automation.web import state_dir as sd
from comic_automation.web.jobs import runner as r
from comic_automation.web.jobs.launch_spec import FileSeal, LaunchSpec
from comic_automation.web.jobs.store import JobStore, VerifiedRequest
from test_web_runner import until
from test_web_server import _start, _wait_for_session, _reap
from test_web_browser_smoke import browser, _login_url  # noqa: F401
from web_support import private_dir
from playwright.sync_api import expect


pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows contained restart fixture")


def test_fixture_tool_writes_fifty_mib_while_server_is_down(tmp_path, browser):
    home = private_dir(tmp_path/"state")
    state = sd.open_state_dir(home, environ={})
    source, registry = tmp_path/"fixture.py", tmp_path/"fixture.json"
    ready, release = tmp_path/"ready", tmp_path/"release"
    source.write_text("import json,pathlib,sys,time\n"
                      "ready,release,logroot=map(pathlib.Path,sys.argv[1:])\n"
                      "ready.write_text('ready')\n"
                      "while not release.exists():time.sleep(.01)\n"
                      "index=next(logroot.glob('*/log/index.json'))\n"
                      "chunk=b'x'*65535+b'\\n'\n"
                      "for i in range(800):\n"
                      " sys.stdout.buffer.write(chunk);sys.stdout.buffer.flush()\n"
                      " deadline=time.monotonic()+30\n"
                      " while True:\n"
                      "  try:\n"
                      "   if json.loads(index.read_text())['offset'] >= (i+1)*65536:break\n"
                      "  except (OSError,ValueError):pass\n"
                      "  assert time.monotonic()<deadline\n"
                      "  time.sleep(.005)\n",encoding="utf-8")
    registry.write_text('{}',encoding="utf-8")
    exe = Path(sys.executable)
    files = tuple(FileSeal(role,path,hashlib.sha256(path.read_bytes()).hexdigest())
                  for role,path in (("interpreter",exe),("source",source),("registry",registry)))
    spec = LaunchSpec(exe,(str(source),str(ready),str(release),str(home/"jobs")),tmp_path,
                      {"SYSTEMROOT":os.environ["SYSTEMROOT"],"TEMP":str(tmp_path),"TMP":str(tmp_path)},
                      files,"fixture-v1",lambda code:"succeeded" if code==0 else "failed")
    store = JobStore(state,verifier=lambda _:VerifiedRequest("fixture","tester",spec.seal_document(),readonly=True),
                     watcher_observation=lambda:False)
    row = store.admit({})
    state.close()  # HTTP owns the console lock; the fixture runner owns only its claim.
    owner = r.Runner.start(store,row["job_id"],row["nonce"],registry=lambda command:spec,
                           limits=r.Limits(poll=.01))
    process = context = None
    try:
        until(owner,lambda:ready.exists() and store.get(row["job_id"])["state"]=="running")
        process = _start(home)
        first = _wait_for_session(home,process)
        context = browser.new_context()
        page = context.new_page()
        page.goto(_login_url(first))
        page.locator("#job-rows button").click()
        expect(page.locator("#job-facts")).to_contain_text("running")
        context.close(); context = None
        _reap(process); process = None
        assert not release.exists()

        # Only now does the already-contained child emit its 50 MiB. No HTTP
        # server is alive and no detached birth or breakaway is attempted.
        release.write_text("go",encoding="utf-8")
        until(owner,lambda:owner.done,timeout=180)
        final = store.get(row["job_id"])
        assert final["state"] == "succeeded", (owner.phase,owner.reason,final)
        receipt = json.loads((home/"jobs"/row["job_id"]/"exit.json").read_bytes())
        assert receipt["logs"]["complete"] and receipt["logs"]["durable_offset"] == 52428800

        # The receipt and contiguous durable index prove the source coverage;
        # the browser below reads the actual mapped bytes, avoiding a second
        # full read of the same 50 MiB solely for fixture setup.
        index = json.loads((home/"jobs"/row["job_id"]/"log/index.json").read_bytes())
        cursor = 0
        for part in sorted(index["segments"]+index["gaps"],key=lambda p:p["start"]):
            assert part["start"] == cursor and part["end"] > cursor
            cursor = part["end"]
        gaps = len(index["gaps"])
        assert cursor == 52428800 and index["offset"] == cursor and index["complete"]
        print(f"durability verified: {cursor} bytes, {gaps} gaps",flush=True)

        process = _start(home)
        second = _wait_for_session(home,process)
        context = browser.new_context(viewport={"width":390,"height":844})
        page = context.new_page()
        page.goto(_login_url(second))
        page.locator("#job-rows button").click()
        try:
            expect(page.get_by_text("Log complete.",exact=True)).to_be_visible(timeout=180000)
        except Exception:
            print(page.evaluate("({status:[...document.querySelectorAll('#job-log-panel [role=status]')].map(n=>n.textContent),cursor:JSON.parse(sessionStorage.getItem('cbz-console-log-tail'))?.cursor})"),flush=True)
            raise
        cache = page.evaluate("JSON.parse(sessionStorage.getItem('cbz-console-log-tail'))")
        assert cache["cursor"] == "52428800" and len(cache["text"]) <= 160000
        expect(page.locator("#job-facts")).to_contain_text("succeeded")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        print(f"restart witness: 52428800 source bytes accounted, {gaps} explicit gaps")
    finally:
        if context is not None: context.close()
        if process is not None: _reap(process)
        if owner.process is not None and owner.process._job.value:
            owner.process.terminate(); owner.process.wait_root(5)
            end=time.monotonic()+5
            while owner.process.active_processes() and time.monotonic()<end:time.sleep(.01)
            if owner.pump:owner.pump.join(5)
            owner.process.close()
        if not owner.claim._closed:owner.claim.close()
