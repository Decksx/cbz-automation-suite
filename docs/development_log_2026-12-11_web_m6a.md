# M6a bounded observation and status API, 2026-12-11

Codex owns the backend and Claude independently reviews. Source base is verified
master **4bf0cf946b173c624f73e8b312aebb97ec1dd9ad** (#231), tree
**8c49b1fcefe6013f8784e9d0f872c4d2531921d1**, identical to approved fb5a33e.
Its parent is 2160d92 (merged #233). Claude's separate read-only watcher card
is draft #235; it develops against route stubs and merges after this route.
The exact final candidate/CI receipts belong in the PR handoff after commits.

## Implementation

- One on-demand observation worker per console, with a five-second monotonic
  request deadline and five-second completed display cache. Source reading,
  root stat/alias validation, non-owning mutex observation, bounded scan and
  final source/root recheck all run inside that worker.
- Root/native calls cannot be safely cancelled as threads. On timeout, callers
  receive unknown and the worker remains reserved until actual exit; no new
  helper/worker can accumulate behind a blocked call. Late results are discarded.
  Shutdown cancels new work and retains the console guard until actual cleanup.
- The fixed PowerShell CIM query streams normalized rows. Only Python candidate
  images carry command lines. Row/command/output caps remain 4096/8192/1 MiB;
  failed or partial enumeration cannot establish absence.
- The helper is born in a private kill-on-close job through JOB_LIST and
  HANDLE_LIST, with no detach, breakaway or assign-after-birth fallback. Only
  this owned job is terminated. Output retention is bounded; root exit, job
  zero and reader EOF precede handle closure and worker reuse. Unproven cleanup
  retains the one worker, including retries of failed native cleanup/close.
- Projection composes the already reviewed root/mutex/process primitives.
  Failure takes precedence over stopped; object-only or ambiguous evidence is
  unverified. No trusted console-ownership source exists in this slice, so a
  definite process is external, never adopted by PID.
- Authenticated GET /api/watcher returns the agreed direct 12-key DTO. Existing
  Host/session/browser-key/CSRF ordering remains in force. Query/body/transfer
  input is rejected before observation. Other methods, including HEAD/OPTIONS,
  return 405 with Allow: GET after the applicable security gates.
- Health and admission remain unchanged. Supervisor still uses watcher_unknown.
  No watcher schema, start/stop route, dashboard card or JobStore mutation is
  introduced here. Missing/failing observation remains a bounded 200/unknown.

## Evidence

Final combined focused run: **311 passed / 8.53s**, covering observer, collector,
route, prior process/mutex guards, common security and M4c tool routes. Two new
native witnesses launch only temporary contained fixture Python helpers: one
valid snapshot and one timed-out helper with a child. Both prove exact process
gone and the private job absent after cleanup. No fixture escapes the inherited
Job Object. A separate server/new-observer focused run passed **68 / 17.24s**
before the final additional guard witnesses; it is not a second full-suite run.
An earlier command selected a nonexistent test filename and collected nothing;
the corrected targeted runs above are the actual test evidence.

Guard mutation checks use process-local source replacement, never repository
runtime edits. Fourteen mutants cover mutex uncertainty, scan completeness,
root recheck, late cache publication, cache expiry/original timestamp,
single-flight saturation, GET-only access, forbidden body/query, expired helper
birth, byte retention, owned-helper termination and job-zero cleanup. Detailed
per-mutant receipts are outside Git in the author's m6a-observer-evidence
scratch directory; the completed count is recorded on the PR.

N4 measurement (OfficePC, Python 3.11, inherited Job Object): three fresh
contained PowerShell queries restricted to the fixture Python PID completed
in **1.750, 1.219 and 1.687 seconds** including birth/parse/cleanup; 3/3 parsed
clear. This does not establish whole-machine scan latency. A slow full scan
must return unknown at the five-second request boundary.

The real read_watch_root stat path is deliberately blocked by an injected
temporary-directory stat adapter in a witness: the request times out, repeated
callers cannot add workers, no CIM helper is born after expiry, and releasing
the stat cannot publish a late cache entry. Cache tests retain original time
and provenance, use monotonic age, and expire at five seconds. Security tests
prove absent/partial/launcher credentials cannot observe and valid mutation
credentials reach 405 without observation. A real temporary-root/parser/worker
composition is exercised through the authenticated route.

No local full suite was run in this wake; fresh CI is the full-suite gate,
followed by independent exact-head review and a clean connector before merge.
No production database/library/root scan, real watcher control, detached runner,
deployment or acceptance claim. Manual accessibility and actual detached
maintenance acceptance remain untested rollout gates. Next: Claude reviews
the exact backend head and integrates one real-route card witness after landing.
