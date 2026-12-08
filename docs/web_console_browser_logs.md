# Browser job/log ownership (D4)

`startJobs()` resolves `{openJob(jobId), refresh(), close()}` after its initial
history request. M5 calls openJob for an admitted ID, including unconfirmed
spawn; it never resubmits the admission. Each selected job owns one abort
controller and one log view. Changing selection or leaving the page aborts
detail/event/action requests, the SSE body and polling waits. A completed old
reply still checks its selection's aborted flag before rendering.

Logs use authenticated fetch with X-Session-Key and an exact decimal
Last-Event-ID header. Complete SSE frames update a bounded model; one network
batch renders through textContent before committing its cursor. A partial
frame, invalid frame or failed render cannot skip unseen bytes. Replay at or
before the displayed cursor is ignored; an unexplained source jump refuses.
Explicit gaps remain visible, with their reason. State versions and progress
generations are compared as BigInt values and do not advance source cursors.
Switching to polling preserves the metadata watermarks that actually rendered,
because durable polling progress may lag the shared SSE observer.

The tail retains at most 160,000 UTF-16 code units and 2,000 source parts. The
DOM uses a single scrollable pre element, at most 24rem high. Earlier displayed
text is evicted with a visible notice. One bounded sessionStorage slot keeps
the selected job ID, nonce, tail and cursor; it does not grow with job history.
A changed identity or malformed cache resets replay to zero. Storage failure
leaves an in-memory checkpoint for the current selection. State/progress are
not persisted in the tab cache; a reload paints them from fresh server frames.
The per-server browser origin/authentication rules remain unchanged.

An unavailable or interrupted stream falls back to read-only JSON log pages
at a 1.5s idle cadence. Advancing pages drain an existing backlog immediately;
no-progress pages still wait. A completed source with unread saved bytes also
switches from the live stream to paged catch-up, preserving its displayed
checkpoint rather than waiting through the shared reader's live cadence.
Log EOF alone does not end lifecycle observation: it can precede receipt
publication and finalization. Both transports stop only once a terminal
job has a complete log (or no observed log). The stream renders and commits
its final batch before cancelling the reader; polling keeps the 1.5s idle
cadence while waiting for terminal state after EOF. Uncertain jobs remain
observed until an operator resolves them. A 401/SESSION_EXPIRED asks
the operator to relaunch and affects no job. A missing job or invalid cursor
ends this observation; other evidence failures remain visible while retrying.

Controls send the latest displayed nonce and version. Cancel is offered only
before claim; recheck only for uncertain jobs and with a note; acknowledgement
requires a note. No action retries automatically. A stale refusal asks for a
refresh. Wider-than-safe-Number action versions disable these controls rather
than round the JSON integer fence. The backend remains authoritative; no
process-kill or force-release control is exposed.

Validation includes installed-browser fixtures for selection races, replay,
metadata ordering, partial-frame fallback, failed-render commitment, fenced
actions and 50 MiB of stream traffic with bounded DOM/cache. The restart fixture
also stops its disposable HTTP server before an already-contained fixture tool
writes 50 MiB, verifies its durable receipt/index coverage, then relaunches HTTP
and reads to the exact end in the browser. The producer waits for durable index
acknowledgements so this tests server independence rather than overflow policy;
no production runner budget is changed. It does not run real maintenance or
prove detached-runner admission. Manual accessibility and actual desktop launch
acceptance remain explicit rollout gates. No live deployment or Job Object
escape is implied.
