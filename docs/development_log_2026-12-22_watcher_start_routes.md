# Authenticated watcher Start aliases — 2026-12-22 UTC

POST /api/watcher/start and POST /api/tools/watcher/runs now delegate to the
same start_watcher service after ConsoleApp's Host, session/browser-key,
Origin, CSRF, JSON and command-field gates. Unsupported methods return 405
with Allow: POST. Query parameters and unexpected/missing envelope keys refuse
before the jobs service. The only forwarded values are the fixed watcher tool
id, params, preview digest and explicit confirmation. No status read, cached
absence, caller root, PID, owner or callback authorizes admission.

The shared service calls Supervisor.submit once. RegistryBindings rebuilds
the watcher seal; the real store still obtains a fresh one-use absence proof
after command readback. Runner reconstruction and its independent pre-birth
proof are unchanged. WATCHER_RUNNING gate refusals become fixed 409 responses,
while unavailable services/storage remain 503. SpawnUnconfirmed returns the
committed job id and never retries submission. Parameter errors keep their
existing field/error-list structure.

Final focused checks: 212 passed / 23.40s across Start/preview/M4c routes,
registry bindings, fresh gates and M4c wiring; another 62 passed / 23.98s across
the watcher verifier and runner. The new file adds 101 cases. Fourteen native
integration cases run both aliases over temporary sources, intake roots and a
private ledger, using the real registry helper, bounded observer, binding and
Supervisor. Only scan evidence, parent-job membership and runner birth are
replaced. Running/unknown cases first prime a stopped display cache, then flip
the evidence and require no admission/birth. An accepted request persists one
v2 seal; the other alias then refuses against the same holding ledger.

Six process-local guard controls are caught: exact envelope removed (18 failed),
required observer removed (2), forwarded digest changed (2), WATCHER_RUNNING
mapping removed (6), alias delegation removed (1), uncertain spawn retried (2).
Tracked runtime files are not rewritten by these controls. Diff check is clean.

This is a staged backend delivery: SUPPORTED_TOOLS and the catalogue flags are
unchanged, so the page still offers watcher Preview with Run disabled. The HTTP
aliases themselves accept authenticated Start intent when serving this source;
the UI flag is not a security gate. Catalogue/browser Start integration and
exact console-owner projection remain subsequent units. No new Stop control,
real watcher, detached test birth, protected-library work, desktop deployment
or full local suite. Peer review, both exact-head CI events and clean connector
remain merge gates. The contract records this staging explicitly.
