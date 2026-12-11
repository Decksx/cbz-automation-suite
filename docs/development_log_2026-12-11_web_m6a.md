# M6a bounded observation and status API, 2026-12-11

## Review correction: full-snapshot environment dependency (2026-12-11)

Claude's P1 on initial f6b6389 (#236 comment 7638210990) is confirmed: the
five-key helper environment makes a full CIM snapshot exceed the five-second
request budget. The initial N4 one-PID timings below remain valid for that
restricted fixture, but did not establish full-snapshot performance.

Codex isolates **SYSTEMDRIVE** as the required platform variable. With the
same fixed script and native JOB_LIST launcher, the original environment takes
**6.532s / 483 rows**. Adding only SYSTEMDRIVE gives **1.734s / 481 rows**.
Adding identity/profile settings takes 6.828s, program/module-path settings
6.078s, and COMSPEC, PATHEXT, NUMBER_OF_PROCESSORS, OS or
PROCESSOR_ARCHITECTURE individually take 5.922-6.641s. All runs parse clear;
process counts vary as the host changes. No environment values or raw command
lines are printed. This isolates the variable, not PowerShell's internal
reason for the delay.

The helper now passes exactly SYSTEMROOT, SYSTEMDRIVE, WINDIR, TEMP, TMP and
PATH when present, deriving missing SYSTEMDRIVE from the fixed Windows root.
It does not inherit unrelated credentials/settings. The deterministic wiring
witness asserts that exact allowlist and excludes a sentinel secret. Removing
the SYSTEMDRIVE assignment fails the witness.

The explicit, non-skipping real-host witness is
`C:\Python311\python.exe -B tools/check_watcher_scan.py`. It invokes the real
production collect_scan/_launch/environment for three full local process
snapshots, reports bounded diagnostic metadata, and exits nonzero for unknown
evidence or a missed default **3-second** target. Its target does not change
the server's five-second deadline. Fresh final-source results on OfficePC:
**1.859s, 1.422s, 1.391s**, 3/3 clear and below target. A complete observation
using a temporary watch root and the real full native scan gives **1.422s**,
state stopped, scan_ok true, cached false. No live library/watch root is used.
This host measurement does not guarantee scheduler/visibility/latency on
another host; legitimate deadline or permission failures still return unknown.

Nit resolved too: helper row/command/byte limits use fixed exit codes mapped
to scan_row_limit, scan_command_line_limit and snapshot_too_large. Unreadable
candidate commands remain null so the parser returns
candidate_command_line_unavailable. Deadline expiry is observation_timeout;
other failures remain path-free scan_failed. Actual contained PowerShell
fixture enumerators verify all four reasons (0.656 / 0.625 / 1.766 / 0.796s),
without querying real process data for those failure fixtures.

Fresh focused regression: **318 passed / 8.27s**. **16/16 process-local guard
mutants caught**, including the new SYSTEMDRIVE and helper-reason guards;
the original fourteen are rerun against the changed source. No full local
suite or unchanged-head CI retry. Fresh exact-head independent review,
connector and both CI events remain required.

Shutdown retention is now explicit as an operator-visible limitation in the
contract: a permanently stuck native/root cleanup can keep shutdown and the
console lock waiting indefinitely; the operator may have to end that console
process before restarting it. This follows the existing retain-until-actual-exit
policy; it does not claim cancellation or automatically terminate the console.
The kernel's private kill-on-close job remains the helper crash boundary.

PID 51052 is identified as David's live desktop console, not a Codex test
orphan: it starts at 22:59Z without the test fixture's --port 0, listens on
127.0.0.1:54292, and the deployed session metadata names that same PID/port.
A dead launcher parent is normal for this detached desktop server. Codex read
only PID/port metadata, printed no secret, and did not stop or alter it (hive
#7850). That live server remains deployed master 4bf0cf9, not this candidate.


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
