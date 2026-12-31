"""Installed-browser D4 UI over an authenticated disposable server; no live jobs."""
import json
import re
from urllib.parse import urlsplit, parse_qs

import pytest

from test_web_jobs_browser import jobs_console  # noqa: F401
from test_web_browser_smoke import browser, _login_url  # noqa: F401

sync_api = pytest.importorskip("playwright.sync_api")


def frame(event, data, identity=None):
    return f"event: {event}\n" + (f"id: {identity}\n" if identity else "") + f"data: {json.dumps(data)}\n\n"


def line(text, start, end):
    return frame("log", {"type":"line", "from":str(start), "to":str(end), "text":text,
                         "continued":False, "fragment":False}, str(end))


def metadata(job, end, *, version=2, state="succeeded"):
    return (frame("state", dict(job, state=state, state_version=str(version)))
            + frame("progress", {"generation":"2", "cursor":str(end), "progress":None})
            + frame("log_status", {"eof":True, "log_status":"complete", "proven_offset":str(end)}))


def install(page, rows, stream, *, detail=None, polling=None, action=None):
    """Route only job fixtures; static resources and session gates use the real server."""
    by_id = {r["job_id"]:r for r in rows}

    def route(request):
        assert request.request.headers.get("x-session-key")
        path = urlsplit(request.request.url).path
        if path == "/api/jobs":
            return request.fulfill(json={"jobs":rows, "next":None})
        parts = path.split("/")
        job = by_id[parts[3]]
        if len(parts) == 5:
            if parts[4] == "stream":
                return stream(request, job)
            if parts[4] == "log" and polling:
                return polling(request, job)
            if action:
                return action(request, job)
            return request.fulfill(status=404, json={"error":"NOT_FOUND", "message":"No fixture endpoint"})
        if detail:
            return detail(request, job)
        return request.fulfill(json={"job":job, "events":[], "next":None})

    page.route(re.compile(r".*/api/jobs(?:/.*|\?.*)?$"), route)


def test_stream_replay_metadata_and_fenced_actions(jobs_console, browser):
    session, rows = jobs_console
    job = dict(rows[-1], state="uncertain", state_version=4)
    context = browser.new_context()
    page = context.new_page()
    calls = []
    injection = '<img src=x onerror="window.injected=true">'
    wire = (line(injection, 0, 1) + line(injection, 0, 1)
            + frame("gap", {"type":"gap", "from":"1", "to":"3", "reason":"retention"}, "3")
            + line("last line\n", 3, 4) + frame("state", dict(job, state_version="4"))
            + frame("progress", {"generation":"2", "cursor":"4", "progress":{
                "label":"current", "done":1, "total":2, "percent":50}})
            + frame("progress", {"generation":"1", "cursor":"1", "progress":{
                "label":"stale", "done":0, "total":2, "percent":0}})
            + frame("log_status", {"eof":False, "log_status":"live", "proven_offset":"4"}))

    def action(route, _):
        calls.append(route.request.post_data_json)
        return route.fulfill(status=409, json={"error":"STALE", "message":"Job changed"})

    def detail(route, row):
        later = "?after=" in route.request.url
        return route.fulfill(json={"job":dict(row,state="admitted",state_version=3) if later else row,
                                   "events":[], "next":None if later else "9"})

    def polling(route, row):
        return route.fulfill(json={"cursor":"4","next_cursor":"4","records":[],"state":dict(row,state_version="4"),
            "progress":{"generation":"2","cursor":"4","progress":None},
            "eof":False,"log_status":"live","proven_offset":"4"})

    install(page, [job], lambda r,j:r.fulfill(body=wire, content_type="text/event-stream"), detail=detail, polling=polling, action=action)
    try:
        page.goto(_login_url(session))
        page.locator("#job-rows button").click()
        sync_api.expect(page.locator(".log-tail")).to_contain_text("last line")
        text = page.locator(".log-tail").text_content()
        assert text.count(injection) == 1 and "unavailable: retention" in text and "last line" in text
        assert page.locator(".log-tail img").count() == 0
        assert page.evaluate("window.injected === undefined")
        sync_api.expect(page.get_by_text("current: 1 / 2 (50%)", exact=True)).to_be_visible()
        assert page.evaluate("JSON.parse(sessionStorage.getItem('cbz-console-log-tail')).cursor") == "4"
        page.locator("#job-events-more").click()
        sync_api.expect(page.locator("#job-events-more")).to_be_disabled()
        sync_api.expect(page.locator("#job-facts")).to_contain_text("uncertain")
        sync_api.expect(page.get_by_role("button", name="Cancel before start", exact=True)).to_be_disabled()
        recheck = page.get_by_role("button", name="Recheck uncertain job", exact=True)
        sync_api.expect(recheck).to_be_enabled()  # a note is optional
        page.get_by_label("Operator note").fill("Please recheck termination evidence")
        recheck.click()
        sync_api.expect(page.locator("#jobs-notice")).to_contain_text("The job changed")
        assert calls == [{"nonce":job["nonce"], "state_version":4, "note":"Please recheck termination evidence"}]
    finally:
        context.close()


def test_selection_abort_and_cached_tail_reconnect(jobs_console, browser):
    session, rows = jobs_console
    first, second = rows[:2]
    held, cursors = [], []
    context = browser.new_context()
    page = context.new_page()
    # Simulate a completion already buffered across cancellation: native fetch
    # may no longer be cancellable, so the selection's aborted flag must fence it.
    page.add_init_script("""(() => {
        const original=window.fetch;
        window.fetch=async(path,options)=>{
            if(path===%s) {
                const response=await original(path,{...options,signal:undefined});
                const read=response.json.bind(response);
                response.json=async()=>{const data=await read();window.oldDetailParsed=true;return data;};
                return response;
            }
            return original(path,options);
        };
    })();""" % json.dumps("/api/jobs/"+first["job_id"]))

    def detail(route, job):
        if job["job_id"] == first["job_id"]:
            held.append(route)
            return
        return route.fulfill(json={"job":job, "events":[], "next":None})

    def stream(route, job):
        cursors.append(route.request.headers["last-event-id"])
        return route.fulfill(body=line("selected B\n", 0, 5)+metadata(job,5), content_type="text/event-stream")

    install(page, [first, second], stream, detail=detail)
    try:
        page.goto(_login_url(session))
        page.locator("#job-rows button").nth(0).click()
        page.wait_for_function("document.querySelector('#jobs-status').textContent.includes('Loading job')")
        page.locator("#job-rows button").nth(1).click()
        sync_api.expect(page.locator(".log-tail")).to_have_text("selected B\n")
        assert held
        # A late completed response must never take selection ownership back.
        try:
            held.pop().fulfill(json={"job":first, "events":[], "next":None})
        except sync_api.Error:
            pass  # Fetch cancellation may already have disposed the route.
        page.wait_for_function("window.oldDetailParsed === true")
        page.evaluate("new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))")
        sync_api.expect(page.locator("#job-facts")).to_contain_text(second["job_id"])
        page.reload()
        page.locator("#job-rows button").nth(1).click()
        sync_api.expect(page.get_by_text("Log complete.", exact=True)).to_be_visible()
        assert page.locator(".log-tail").text_content() == "selected B\n"
        assert cursors == ["0", "5"]
    finally:
        context.close()


def test_incomplete_stream_resumes_only_displayed_bytes_through_polling(jobs_console, browser):
    session, rows = jobs_console
    job = rows[-1]
    context = browser.new_context()
    page = context.new_page()
    cursors = []

    def polling(route, _):
        cursors.append(parse_qs(urlsplit(route.request.url).query)["cursor"][0])
        return route.fulfill(json={"cursor":"1", "next_cursor":"2", "records":[
            {"type":"line", "from":"1", "to":"2", "text":"second\n"}],
            "state":dict(job,state="succeeded",state_version="2"), "progress":{
                "generation":"1", "cursor":"1", "progress":{"label":"stale","done":0,"total":2,"percent":0}},
            "eof":True, "log_status":"complete", "proven_offset":"2"})

    live_progress = frame("progress", {"generation":"2", "cursor":"1", "progress":{
        "label":"current", "done":1, "total":2, "percent":50}})
    install(page, [job], lambda r,j:r.fulfill(body=line("first\n",0,1)+live_progress+"event: log\nid: 2\ndata: {",
                                            content_type="text/event-stream"), polling=polling)
    try:
        page.goto(_login_url(session))
        page.locator("#job-rows button").click()
        sync_api.expect(page.get_by_text("Log complete.", exact=True)).to_be_visible()
        assert page.locator(".log-tail").text_content() == "first\nsecond\n"
        sync_api.expect(page.get_by_text("current: 1 / 2 (50%)", exact=True)).to_be_visible()
        assert cursors == ["1"]
        assert page.evaluate("JSON.parse(sessionStorage.getItem('cbz-console-log-tail')).cursor") == "2"
    finally:
        context.close()


def test_fifty_mib_stream_keeps_dom_and_tab_cache_bounded(jobs_console, browser):
    session, rows = jobs_console
    job = rows[-1]
    text = "x" * 65535 + "\n"
    wire = "".join(line(text, i*65536, (i+1)*65536) for i in range(800)) + metadata(job,52428800)
    context = browser.new_context(viewport={"width":390,"height":844})
    page = context.new_page()
    install(page, [job], lambda r,j:r.fulfill(body=wire, content_type="text/event-stream"))
    try:
        page.goto(_login_url(session))
        page.locator("#job-rows button").click()
        sync_api.expect(page.get_by_text("Log complete.", exact=True)).to_be_visible(timeout=60000)
        result = page.evaluate("""() => {
            const node=document.querySelector('.log-tail');
            const cache=JSON.parse(sessionStorage.getItem('cbz-console-log-tail'));
            return {text:node.textContent.length,cached:cache.text.length,cursor:cache.cursor,
                    height:node.clientHeight,scroll:node.scrollHeight,mobile:document.documentElement.scrollWidth<=innerWidth};
        }""")
        assert result["cursor"] == "52428800"
        assert result["text"] <= 160000 and result["cached"] <= 160000
        assert result["height"] <= 384 and result["scroll"] > result["height"]
        assert result["mobile"]
    finally:
        context.close()


def test_failed_render_does_not_commit_unseen_source_bytes(jobs_console, browser):
    session, rows = jobs_console
    job = rows[-1]
    context = browser.new_context()
    page = context.new_page()
    cursors = []
    page.add_init_script("""(() => {
        const d=Object.getOwnPropertyDescriptor(Node.prototype,'textContent');
        Object.defineProperty(Node.prototype,'textContent',{...d,set(value){
            if(this.matches?.('.log-tail') && String(value).includes('first') && !window.failedRender) {
                window.failedRender=true;throw new Error('fixture render failure');
            }
            return d.set.call(this,value);
        }});
    })();""")

    def polling(route, _):
        cursors.append(parse_qs(urlsplit(route.request.url).query)["cursor"][0])
        return route.fulfill(json={"cursor":"0", "next_cursor":"1", "records":[
            {"type":"line", "from":"0", "to":"1", "text":"first\n"}],
            "state":dict(job,state="succeeded",state_version="2"), "progress":{
                "generation":"1", "cursor":"1", "progress":None},
            "eof":True, "log_status":"complete", "proven_offset":"1"})

    install(page, [job], lambda r,j:r.fulfill(body=line("first\n",0,1)+metadata(job,1),
                                            content_type="text/event-stream"), polling=polling)
    try:
        page.goto(_login_url(session))
        page.locator("#job-rows button").click()
        sync_api.expect(page.locator(".log-tail")).to_have_text("first\n")
        assert cursors == ["0"]
        assert page.evaluate("JSON.parse(sessionStorage.getItem('cbz-console-log-tail')).cursor") == "1"
    finally:
        context.close()


@pytest.mark.parametrize("initial_empty", [False, True])
def test_polling_drains_backlog_but_waits_when_no_record_advances(jobs_console, browser, initial_empty):
    session, rows = jobs_console
    job = rows[-1]
    context = browser.new_context()
    page = context.new_page()
    page.add_init_script("""(() => {
        const original=window.setTimeout;window.pollWaits=[];
        window.setTimeout=(fn,ms,...args)=>{
            if(ms===1500)window.pollWaits.push(ms);
            return original(fn,ms,...args);
        };
    })();""")
    cursors = []
    empty = [initial_empty]

    def polling(route, _):
        start = int(parse_qs(urlsplit(route.request.url).query)["cursor"][0])
        cursors.append(start)
        end = start if empty[0] else start+1
        empty[0] = False
        return route.fulfill(json={"cursor":str(start),"next_cursor":str(end),"proven_offset":"3",
            "records":[] if end==start else [{"type":"line","from":str(start),"to":str(end),"text":"line\n"}],
            "state":dict(job,state="succeeded",state_version="2"),"progress":{"generation":"2","cursor":"0","progress":None},
            "eof":end==3,"log_status":"complete" if end==3 else "live"})

    install(page,[job],lambda r,j:r.fulfill(status=503,json={"error":"STREAM_LIMIT"}),polling=polling)
    try:
        page.goto(_login_url(session))
        page.locator("#job-rows button").click()
        sync_api.expect(page.get_by_text("Log complete.",exact=True)).to_be_visible()
        assert cursors == ([0,0,1,2] if initial_empty else [0,1,2])
        assert page.evaluate("window.pollWaits") == ([1500] if initial_empty else [])
        assert page.locator(".log-tail").text_content() == "line\n"*3
    finally:
        context.close()


def test_completed_backlog_switches_from_open_stream_to_page_reads(jobs_console, browser):
    session, rows = jobs_console
    job = rows[-1]
    context = browser.new_context()
    page = context.new_page()
    wire = line("line\n",0,1)+frame("log_status",{"eof":False,"log_status":"complete","proven_offset":"2"})
    # The stream stays open, as the real shared reader does. Bulk catch-up
    # must actively cancel it rather than wait for EOF or another live poll.
    page.add_init_script("""(() => {
        const original=window.fetch;
        window.fetch=(path,options)=>String(path).endsWith('/stream') ? Promise.resolve(new Response(
            new ReadableStream({start(c){c.enqueue(new TextEncoder().encode(%s));},cancel(){window.backlogCancelled=true;}}),
            {headers:{'Content-Type':'text/event-stream'}})) : original(path,options);
    })();""" % json.dumps(wire))
    cursors = []

    def polling(route, _):
        cursors.append(parse_qs(urlsplit(route.request.url).query)["cursor"][0])
        return route.fulfill(json={"cursor":"1","next_cursor":"2","proven_offset":"2",
            "records":[{"type":"line","from":"1","to":"2","text":"line\n"}],
            "state":dict(job,state="succeeded",state_version="2"),"progress":{"generation":"2","cursor":"2","progress":None},
            "eof":True,"log_status":"complete"})

    install(page,[job],lambda r,j:r.abort(),polling=polling)
    try:
        page.goto(_login_url(session))
        page.locator("#job-rows button").click()
        sync_api.expect(page.get_by_text("Log complete.",exact=True)).to_be_visible()
        assert cursors == ["1"]
        assert page.evaluate("window.backlogCancelled === true")
        assert page.locator(".log-tail").text_content() == "line\nline\n"
    finally:
        context.close()


@pytest.mark.parametrize("initial_running", [False, True])
def test_stream_closes_after_final_display_and_terminal_lifecycle(jobs_console, browser, initial_running):
    """Keep SSE open at EOF: only a rendered final batch and terminal state may cancel it."""
    session, rows = jobs_console
    job = rows[-1]
    context = browser.new_context()
    page = context.new_page()
    wire = line("finished\n",0,1)+metadata(job,1,state="running" if initial_running else "succeeded")
    page.add_init_script("""(() => {
        const original=window.fetch;
        window.fetch=(path,options)=>String(path).endsWith('/stream') ? Promise.resolve(new Response(
            new ReadableStream({start(c){window.fixtureStream=c;c.enqueue(new TextEncoder().encode(%s));},
                                cancel(){window.finishedCancelled=true;}}),
            {headers:{'Content-Type':'text/event-stream'}})) : original(path,options);
    })();""" % json.dumps(wire))
    install(page,[job],lambda r,j:r.abort())
    try:
        page.goto(_login_url(session))
        page.locator("#job-rows button").click()
        if initial_running:
            sync_api.expect(page.get_by_text("Log complete; waiting for job status.",exact=True)).to_be_visible()
            assert page.evaluate("window.finishedCancelled !== true")
            final = metadata(job,1,version=3)
            page.evaluate("wire=>window.fixtureStream.enqueue(new TextEncoder().encode(wire))",final)
        sync_api.expect(page.get_by_text("Log complete.",exact=True)).to_be_visible()
        page.wait_for_function("window.finishedCancelled === true",timeout=5000)
        assert page.locator(".log-tail").text_content() == "finished\n"
        assert page.evaluate("JSON.parse(sessionStorage.getItem('cbz-console-log-tail')).cursor") == "1"
    finally:
        context.close()


def test_polling_log_eof_keeps_observing_until_job_finalizes(jobs_console, browser):
    """Producer EOF precedes its receipt; polling must still render the later terminal state."""
    session, rows = jobs_console
    job = rows[-1]
    context = browser.new_context()
    page = context.new_page()
    cursors = []

    def polling(route, _):
        cursors.append(parse_qs(urlsplit(route.request.url).query)["cursor"][0])
        first = len(cursors)==1
        return route.fulfill(json={"cursor":"0" if first else "1","next_cursor":"1","proven_offset":"1",
            "records":[{"type":"line","from":"0","to":"1","text":"finished\n"}] if first else [],
            "state":dict(job,state="running" if first else "succeeded",state_version="2" if first else "3"),
            "progress":{"generation":"2","cursor":"1","progress":None},"eof":True,"log_status":"complete"})

    install(page,[job],lambda r,j:r.fulfill(status=503,json={"error":"STREAM_LIMIT"}),polling=polling)
    try:
        page.goto(_login_url(session))
        page.locator("#job-rows button").click()
        sync_api.expect(page.locator("#job-facts")).to_contain_text("succeeded")
        sync_api.expect(page.get_by_text("Log complete.",exact=True)).to_be_visible()
        assert cursors == ["0","1"]
        assert page.locator(".log-tail").text_content() == "finished\n"
    finally:
        context.close()


def test_polling_rejects_partial_page_and_replays_from_displayed_checkpoint(jobs_console, browser):
    """A rejected page must not leave an unseen cursor in the model on retry."""
    session, rows = jobs_console
    job = rows[-1]
    context = browser.new_context()
    page = context.new_page()
    cursors = []

    def polling(route, _):
        cursors.append(parse_qs(urlsplit(route.request.url).query)["cursor"][0])
        if len(cursors) == 1:
            records = [
                {"type":"line", "from":"6", "to":"12", "text":"first\n",
                 "continued":False, "fragment":False},
                {"type":"gap", "from":"12", "to":"18", "reason":"invalid-fixture-reason"},
            ]
        else:
            # Replaying the same source bytes in a larger valid record must
            # not collide with the unseen offset left by the rejected page.
            records = [{"type":"line", "from":"6", "to":"18", "text":"first\nlast!\n",
                        "continued":False, "fragment":False}]
        return route.fulfill(json={"cursor":"6", "next_cursor":"18", "proven_offset":"18",
            "records":records, "state":dict(job,state="succeeded",state_version="2"),
            "progress":{"generation":"2", "cursor":"18", "progress":None},
            "eof":True, "log_status":"complete"})

    # Commit an existing prefix before entering polling, then fail halfway
    # through a page. Both the old prefix and recovered bytes must appear once.
    install(page, [job], lambda r,j:r.fulfill(
        body=line("saved\n",0,6)+"event: log\ndata: {", content_type="text/event-stream"), polling=polling)
    try:
        page.goto(_login_url(session))
        page.locator("#job-rows button").click()
        sync_api.expect(page.get_by_text("Log complete.",exact=True)).to_be_visible(timeout=10000)
        assert cursors == ["6", "6"]
        assert page.locator(".log-tail").text_content() == "saved\nfirst\nlast!\n"
        cache = page.evaluate("JSON.parse(sessionStorage.getItem('cbz-console-log-tail'))")
        assert cache["cursor"] == "18" and cache["text"] == "saved\nfirst\nlast!\n"
    finally:
        context.close()
