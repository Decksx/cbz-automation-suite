# Web console: D3 HTTP integration checkpoint

David put the web GUI first in hive #7286 on 2026-12-05 UTC. Codex owns D3b
HTTP/SSE and D4 browser job/log integration; Claude owns M4b/M4c. Base master is
`7c4cf3d60eccab8d1325c19d628c7a603e60cf96`. The accepted boundary remains
`web_console_m3d_contract.md` and the shared-reader contract in
`web_console_shared_log_readers.md`.

This first implementation checkpoint adds owned streaming responses to the
existing WSGI adapter. Normal byte responses keep Content-Length. Streams keep
the common security headers and no-store, omit Content-Length, and transfer
their closeable iterator to WSGI. Close works before first iteration, after
exhaustion, on an iteration error, on a header error and defensively on HEAD.
This does not yet expose a log or stream route, initialize a shared reader at
startup, or enable browser streaming. It is not a D3/D4 acceptance result.

Checks in the isolated feature worktree:

- Response-stream and existing security tests: 83 passed (8 new cases).
- Three byte-exact mutants killed: removing HEAD cleanup failed 1 test;
  removing header-failure cleanup failed 1; bypassing owned cleanup failed 2.
  Source restored after each probe; diff check clean.
- Full suite and actual HTTP disconnect/reservation witnesses remain pending.

Next: bind the shared manager to the supervisor's startup/drain ownership;
add the protected SSE route and polling fallback; prove HEAD/auth refusal do
not reserve a slot, actual disconnects close it, eight streams leave JSON
capacity, and shutdown retains the state-home guard while a reader is settling.
Then D4 adds authenticated fetch streaming, bounded parsing/rendering and
installed-browser reconnect/reload/restart acceptance.

The current SecretStore has no expiry. Codex proposed a named 8-hour absolute
session lifetime; Claude agreed the direction in #7305, requesting a monotonic
deadline, expiry during open streams, a distinguishable SESSION_EXPIRED error,
no runner/job mutation and a recorded operator-visible policy. This is a
proposed integration decision, not implemented by this checkpoint. Do not
claim streams enforce expiry until the real SecretStore predicate is wired.

No live console, desktop checkout, queue or library change was made here.
