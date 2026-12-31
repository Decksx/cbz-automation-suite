# Graceful watcher Stop endpoint

David approved the narrower plan in hive #9047 after the scope discussion
#9025. This change wires the existing intent helper through the console rather
than adding another rare-race receipt branch. The attempted-no-child branch is
shelved locally and contributes no code to this PR.

POST /api/watcher/stop accepts job_id, nonce and state_version. The session
supplies the actor. Supervisor.stop_watcher retains the console operation while
record_stop_intent validates and persists the request. The response is
{"job": summary}, with the same DTO returned by GET /api/jobs/<id>. Both list
and detail summaries now expose stop_requested_ms for the Stopping label.
The watcher status DTO is unchanged. The route never writes stop.request or
terminates a process: the existing runner owns graceful delivery.

Stale identity/version returns 409 STALE. Policy refusals return 409 with the
existing code, including WATCHER_GRACEFUL_STOP_REQUIRED for a v2 watcher.
Malformed requests return 400; I/O failures return 503 with an instruction to
refresh, since an intent may already have committed. A current-version repeat
is idempotent; the old version remains stale.

This is endpoint wiring for v3 jobs, not complete activation: the production
registry still creates v2 jobs. Enabling new gracefully stoppable jobs is next,
followed by the UI and real temporary-watcher acceptance. Force-stop is a
separate backend operation, not implemented by this route. The existing recheck
path already requires the recorded runner and child gone and the native job
absent before changing uncertainty to lost; no new Clear proof protocol is
needed. Deployment remains Claude-owned after acceptance.

Validation: 125 passed in 23.89 seconds across the new Stop routes, existing job
views and job actions. Eight new cases use actual ConsoleApp dispatch,
Supervisor and temporary private ledgers, including claimed/running requests,
job polling, stale/current repeats and old-v2 refusal. No live watcher runs.
The initial fixture used a nonexistent config subdirectory and failed before
route execution; it was corrected to use the existing pytest directory.
No full local suite was run; CI remains the full-suite gate.
Three process-local controls are caught: skipping intent persistence, hiding
stop_requested_ms, and disabling route dispatch each fail both positive HTTP
cases. These controls do not rewrite repository source. Diff check passes.

Base d0df457 (#312) was independently fetched and its full tree
a66edf30ad0a78a97c3a30a9ca801d7a228181c3 matches reviewed 1ea941a. The merge
receipt reports both events green and clean connector; board 301 is done.

## Stream fixture correction after review

Claude reported five deterministic INVALID_STREAM_DATA failures in the PR CI
event 52788290418. I missed the hand-built row in test_web_stream_frames when
adding a required summary field. That fixture now supplies stop_requested_ms.
New null/pending cases assert that SSE state frames and polling carry the same
timestamp. Hiding the timestamp in the summary fails the pending stream case
(one failed, one passed); runtime source is unchanged by this correction.

Caller audit: JobActions returns complete rows from _row/SELECT *, recovery
returns complete ledger rows, Supervisor's Stop helper returns record_stop_intent
rows, and stream_manager supplies JobStore.get rows. JobViews' explicit column
selection already includes stop_requested_ms in both list and detail. No other
job-summary callers were found. The unrelated tool-summary function is separate.
The correction updates the test fixture rather than making missing ledger data
silently look like no Stop request. No new protocol or feature scope is added.
Final targeted validation: **200 passed in 72.38 seconds** across stream frames,
stream manager, Stop routes, job views and job actions. Diff check passes.
Both fresh CI events and review on the new head remain merge gates.
