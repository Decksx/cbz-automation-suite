# D4 browser log integration checkpoint

Base is the reviewed D3b candidate 01df954. This checkpoint adds the pure
incremental browser decoder and stream-reader cleanup component. It does not
yet connect authenticated fetch, render a log tail, add job controls, persist
cursors, or complete installed-browser/restart acceptance.

The decoder bounds retained text, wire-frame bytes and field count, accepts
only the console's event vocabulary, preserves decimal 64-bit source IDs and
allows IDs only on matching log/gap ranges. It handles CRLF, UTF-8 splits,
heartbeat comments and truncated input without advancing a cursor. The caller
must synchronously render a complete frame before persisting its ID.
readEventStream cancels and releases its reader on abort or rendering failure.

Node v24.19.0 checks: six cases passed, including every chunk width for a
multibyte/CRLF frame, cursors above JavaScript's exact Number range, framing
limits, rejected metadata IDs, abort during a partial frame and render failure.
Four independent mutants were killed: wire byte bound, metadata cursor guard,
truncation rejection and reader cancellation. Source restored; no browser/DOM
acceptance or deployment is claimed by these checks.

The authenticated fetch helper now sends X-Session-Key and an exact decimal
Last-Event-ID header, propagates AbortSignal for JSON and SSE, exposes JSON
expiry/refusal errors, and rejects/cancels successful non-SSE bodies. Three
Node fetch cases pass alongside the six decoder cases. Scratch-only mutants
dropping the stream key or AbortSignal, or rounding the cursor through Number,
each fail the fetch witness. No repository source was mutated by these probes.

Next: bounded textContent log rendering, job-selection abort ownership, cursor and
state/progress dedup storage, polling fallback and installed Edge acceptance.
The D3b transport and M4c run routes retain their separate merge/rollout gates.

## Bounded expiry regression witness

Claude's final #221 review approved 01df954 and noted that removing the session
deadline made the real HTTP test hang. Its fixture emits frequent heartbeats,
so a socket idle timeout cannot bound response.read(). The test now reads
bounded lines under a five-second total deadline and caps the retained bytes.
All five HTTP tests pass. A process-local mutant removing only session_valid's
deadline now fails at the explicit five-second assertion and finishes in
15.03s including fixture cleanup. No application source changed, no repository
source mutation was used, and no detached runner was born by this check.

## Job/log page integration

The D4 view now mounts inside the existing job detail and returns the M5
controller interface `{openJob, refresh, close}`. It aborts old selections,
renders a bounded tail, persists displayed source checkpoints, deduplicates
versions/generations and switches to polling when a stream cannot continue.
Cancel-before-start, uncertain recheck and note acknowledgement use the latest
displayed nonce/version and never retry actions automatically. Component CSS
is separate; main.js, index.html and console.css remain Claude's M5 ownership.

Five installed-browser fixtures pass, including 50 MiB stream traffic, stale
detail completion, cached replay, truncated frames, older polling metadata and
failed-render cursor commitment. Four pure model cases pass. Seven additional
guard mutants are detected (tail bounds: 2 failures; progress ordering, render
commit ordering, fallback metadata watermark, stale facts, selection abort and
batch commitment: 1 each). Each source was byte-restored before the next run.

Protocol and remaining acceptance gates: web_console_browser_logs.md. The
fixture traffic does not prove real-tool durability while the server is down.
Manual accessibility and detached-runner acceptance remain untested. A fresh
broad result and exact-head review/CI are required before merge.

## Restart and backlog catch-up

Full tests/web at 8bdc472 completed: 1,137 passed / 3 skipped / one failure,
475.03s. The sole failure is the previously reproduced local Playwright browser
defaults assertion; this is a qualified predecessor result.

The real contained-fixture restart witness now passes (132.70s): the HTTP
server stops before the fixture tool writes 52,428,800 bytes; receipt and index
prove contiguous durable coverage with zero gaps; a newly launched server and
browser recover the exact cursor with bounded DOM/cache. No detached birth or
Job Object escape occurs. Early scratch drafts rejected an invalid drain budget,
or hit the normal uncertain/drain guard with an unpaced burst. The final paced
fixture uses durable-index handshakes and unchanged production budgets.

That acceptance exposed slow catch-up: live shared-reader cadence and an idle
delay between every polling page made old complete logs take minutes to load.
The view now cancels a complete-but-unread stream into paged catch-up, drains
advancing pages immediately and waits only on no-progress pages. Three browser
witnesses pass. Asset-only mutants of bulk draining, the no-progress guard and
the stream-to-pages switch fail 2, 1 and 1 tests respectively; repository bytes
remain untouched by those probes. A fresh broad run at the follow-up head is
required. Manual accessibility and actual desktop maintenance launch remain
unclaimed; fixture acceptance is not that production proof.

## Successor lifecycle correction (2026-12-08)

The saved correction to connector findings 4811511428 / 4811511430 is
validated and committed: runtime 451a1c2, regression cases 7606109, protocol
a29b4b8. Log EOF can precede lifecycle finalization. Polling therefore keeps
observing at its idle cadence until terminal state; SSE explicitly flushes
and cancels its reader once both terminal state and log completion settle.
Existing fixtures now report terminal state where their completed-log claims
require it, rather than modelling a permanently running completed fixture.

Narrow installed-Edge run: 11 passed / 74.55s, including three added cases
(two stream completion orderings and polling EOF before finalization).
Four isolated browser-asset mutants fail their intended witnesses without
changing repository bytes:

| Guard removed | Failed witnesses |
|---|---|
| terminal stream closure | both stream completion cases (2) |
| terminal-state requirement | initially running stream (1) |
| lifecycle polling after EOF | polling finalization case (1) |
| render/commit before stream cancellation | initially terminal stream (1) |

Full suite at the correction source (a29b4b8): 7,719 passed / 11 skipped /
2 failed in 649.55s. The two native server-lifetime cases are explicitly
deselected: they can attempt Job Object breakaway, prohibited in this session.
One failure is the previously reproduced Playwright 1.48 browser-defaults
assertion (CI pins 1.65.1). The other is PermissionError reading the native
crash fixture's owner-ready file at the receipt handshake. This qualified
result is not all-green; narrow candidate/base checks are being recorded
separately. No native recovery source changed in this correction.

M5 #226 has meanwhile merged as b083989, with verified tree parity to
approved 20834c2. Integration and fresh combined-page validation follow this
checkpoint. Manual accessibility and actual detached maintenance acceptance
remain unclaimed. No production operation or Job Object escape occurred.

## M5 integration checkpoint (2026-12-08)

Merged verified M5 master b083989 without conflicts or rewriting the feature
branch; integration commit b679059. Fresh combined checks: 33 passed / 127.10s
(11 live-log browser cases, seven tools cases, 13 static checks, two independent
M5-to-D4 probes). Both normal and unconfirmed intercepted admissions open the
selected job and completed log. Removing only main.js's openJob callback fails
both independent probes (2 failed / 21.37s); repository bytes remain untouched.

The five native crash-handshake cases pass on both the correction candidate
(24.68s) and unchanged b083989 master (7.61s). The earlier full-run readiness
file PermissionError did not reproduce in either narrow run; this does not
relabel the earlier full run as green or establish a baseline reproduction.

At this checkpoint a fresh full suite over the integrated source is finishing.
Its completion/failure receipt belongs on PR #225 and in maintained swarm
context; the pre-integration 7,719/11/2 result above is not that fresh result.
The integration leaves all runtime/test bytes equal to b679059, and subsequent
changes in this checkpoint are documentation only. Exact-head peer review,
CI and connector review still gate merge. Actual detached maintenance and
manual accessibility remain rollout gates, with no live deployment claimed.
