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

Next: authenticated fetch helper using X-Session-Key and Last-Event-ID headers,
bounded textContent log rendering, job-selection abort ownership, cursor and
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
