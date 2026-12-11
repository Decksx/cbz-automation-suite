"""M4c acceptance: a real `maintenance --dry-run` admitted through /runs runs to `succeeded`.

This needs a real detached runner birth. Supervisor.submit refuses that from inside
an inheriting Job Object (DETACHED_RUNNER_PARENT_IN_JOB), and so does this test: it
SKIPS there and never tries to escape. A skip is an explicit untested gate, not
proof that the first usable runner works (M4c contract §4). The manual equivalent is
in docs/web_console_m4c_contract.md's acceptance note and the PR body.
"""
import os
import time

import pytest

from comic_automation.web import server
from comic_automation.web import state_dir as sd
from comic_automation.web.jobs.supervisor import parent_job_membership
from web_support import LABEL, PORT, call, login, post_headers, private_dir

pytestmark = [
    pytest.mark.skipif(os.name != "nt", reason="Windows launch semantics"),
    pytest.mark.skipif(os.name == "nt" and parent_job_membership(),
                       reason="UNTESTED GATE: this process is inside a Job Object, so a detached runner cannot be born"),
]


def test_a_real_maintenance_dry_run_runs_to_succeeded(tmp_path):
    library = tmp_path / "Library"
    (library / "Series").mkdir(parents=True)
    home = private_dir(tmp_path / "state", config=f"[paths]\nlibrary = ['{library}']\n")
    state = sd.open_state_dir(home, environ={})
    http, app = server.build_server(state, 0)
    # web_support's in-process client uses a fixed host; a real server has an
    # ephemeral port and a fresh browser label, so without this the sign-in is
    # refused (found 2026-12-11: this test had never run, as it skips in every
    # Job Object). Requests go straight to the WSGI app, never the socket.
    app.port, app.origin_label = PORT, LABEL
    try:
        auth, csrf = login(app)
        params = {"root": str(library / "Series")}
        pv = call(app, "POST", "/api/tools/maintenance/preview", headers=post_headers(auth, csrf), body={"params": params})
        assert pv.status == 200 and pv.json["dry_run"] is True
        run = call(app, "POST", "/api/tools/maintenance/runs", headers=post_headers(auth, csrf),
                   body={"params": params, "seal_digest": pv.json["seal_digest"], "confirm_normal_run": False})
        assert run.status == 202, run.body
        job_id = run.json["job_id"]
        deadline = time.monotonic() + 120
        state_name = None
        while time.monotonic() < deadline:
            state_name = call(app, "GET", f"/api/jobs/{job_id}", headers=auth).json["job"]["state"]
            if state_name in ("succeeded", "failed", "refused", "lost", "uncertain", "stopped"):
                break
            time.sleep(1)
        assert state_name == "succeeded"
        log = call(app, "GET", f"/api/jobs/{job_id}/log", headers=auth)
        assert log.status == 200 and log.json["records"]
    finally:
        http.server_close()
        state.close()
