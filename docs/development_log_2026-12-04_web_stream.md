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

## HTTP integration implemented (2026-12-05 UTC)

The next candidate adds the protected SSE and polling routes, current-nonce
binding after capacity reservation, the supervisor's initialization/drain
ownership, 16 bounded HTTP workers and the named eight-hour monotonic session
lifetime. The transport details and polling-progress limitation are in
`web_console_job_log_http.md`; D4 remains unimplemented.

Focused response/security/route/expiry/socket tests: 108 passed. Adjacent
supervisor/log-route/socket check: 34 passed / 2 host-dependent skips. The
existing shared-reader tests also passed during integration; a fixture unpack
error and a startup-close error vocabulary regression were corrected before
the final candidate. The socket capacity test accepts best-effort 503 or the
observed Windows reset at total worker saturation, while requiring strict JSON
success with eight streams and a strict ninth-stream 429.

Nine integration mutants killed: expiry during delivery, expiry on new HTTP
requests, HEAD opening a subscription, stream-cap bypass, missing manager close,
missing settling-reader wait, hiding a vanished polled index, ignoring a
polling generation change and removing JSON worker reserve. Source bytes were
restored after each probe; evidence is in the owner's scratch area. These are
in addition to the earlier three response-adapter mutants. Broad checks, CI,
independent exact-head review and pinned merge are still pending at this entry.

## Independent review fixes (2026-12-05 05:46 UTC)

Claude's review of d8803e2 found that the polling lifecycle fence lacked a
witness and the route repeated a manager-owned session predicate. New tests
now exercise a supported pre-tool stop during a source read and an injected
nonce replacement after the final observation identity check. Each independently
requires LOG_VIEW_CHANGED. The redundant open-time predicate is removed with
its ownership explained at the call site.

Expiry now sends one final ID-free SESSION_EXPIRED error frame, then closes;
real HTTP and buffered-delivery tests cover it. Unproved HTTP worker birth
retains its capacity reservation until a worker finalizer or process exit.
Expired-session memory retention is documented as a per-launcher-bootstrap,
per-server-run choice for specific expiry diagnostics and complete redaction.

The expanded 14 integration mutants all fail their named witnesses, including
separate lifecycle/nonce fences, worker-birth reservation and expiry framing.
Sources are restored after every probe. Normal focused/broad validation is
required for the resulting head; earlier source approvals do not transfer.

Validation correction: a scratch broad-test wrapper initially lacked the
multiprocessing main guard, allowing spawned children to re-enter and overwrite
its logs. Those runs were stopped, no owned survivors remained, and their logs
were archived as invalid. No broad result is claimed from them. The scratch
launcher is now guarded and was checked with an __mp_main__ import that leaves
cwd and output files unchanged. Normal python -m pytest results above remain
valid; the application code and production were unaffected by the wrapper error.
