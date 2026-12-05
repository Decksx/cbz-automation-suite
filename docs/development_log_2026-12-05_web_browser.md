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
