# M6a: read-only watcher observation contract

Accepted contract #228, with implementation checkpoints below. Basis: comic master
`6db693c40e50e244f1ba365a40df53abeac2b092`, design sections 6 and 14,
`watcher_single_instance.md`, `watcher_graceful_stop.md`, and the M4c contract.
Codex leads; Claude independently reviews. The split is agreed in hive #7628.
This document does not claim that the observer or endpoint exists yet.

## Scope and unchanged boundaries

M6a adds a bounded observation component and authenticated `GET /api/watcher`.
It creates no watcher schema, Start/Stop route, watcher card or job. The server
continues passing `watcher_unknown` to admission; normal writing admission is
not enabled by this PR. No component may turn a displayed observation into an
authoritative `False` for `JobStore`.

M1 remains the authoritative watcher exclusion mechanism. M1b's stop file,
owned-job stop fencing and the watcher interrupt/recovery gate retain their
separate contracts. No terminate fallback or external-process control is added.
Writer-gate owner JSON remains diagnostic, never proof of quiescence.

## Trusted input and physical identity

Use `config.watcher_watch_folder()` to read the current source bytes without
importing `scripts.cbz_watcher` and triggering its logging side effects. The
source path is server-selected; the endpoint accepts no root or source path.
A missing, unreadable or nonliteral WATCH_FOLDER produces `unknown`.

Require an existing directory and positive `st_dev`/`st_ino`. Follow aliases as
M1 does, compare supplied and resolved identities, and recheck them after the
observation. Changed or unprovable identity produces `unknown`. Never create a
directory or choose a path-string/lock-file fallback. The key is exactly M1's
`Global\CBZWatcher-<st_dev:x>-<st_ino:x>`.

## Mutex existence, without ownership

Call only `OpenMutexW(SYNCHRONIZE, FALSE, name)`. Close every returned handle in
a `finally`, including subsequent scan/projection failures. Do not cache a
handle. The observer never calls CreateMutex, WaitForSingleObject (even with
zero timeout), ReleaseMutex or an ownership-taking helper.

Successful open means **object present**, not that a live watcher holds it.
M1's abandoned-owner witness already demonstrates an object surviving through
a separate non-owning handle after its holder dies. Present without a verified
process is `unverified`, never `stopped`. ERROR_FILE_NOT_FOUND is the only
absent result. Access denied and every unexpected error produce `unknown`;
they are not absence or permission to try another backend.

## Bounded legacy-process evidence

Use a bounded CIM Win32_Process snapshot to detect the module/script forms
below, including pre-M1 watchers. Parse evidence as data; never execute a
command line. Compare image names case-insensitively by their exact basename.
Only `python.exe`, `pythonw.exe` and `py.exe` are candidate images. An unreadable
command line for one of these candidates makes the scan incomplete (`unknown`).
An unreadable command line on any other image is irrelevant; it must not poison
the scan. An unreadable image name or malformed row is incomplete evidence.

Tokenize candidate command lines with Windows `CommandLineToArgvW` semantics,
including quoting/backslash handling. Determine the interpreter execution
position, rather than searching a raw string for a substring. Recognize Python
no-value switches and value-taking `-W`, `-X` switches before execution, and
`py.exe` version selectors; unrecognized interpreter syntax is incomplete
evidence, never a definite match or proof of absence. `-c`, `-m`, the script
argument and `--` end interpreter-option parsing according to their normal
roles. Text after `-c` is code data, not a script argument.

| Candidate evidence | Classification |
|---|---|
| Execution mode `-m` with its module argument exactly `scripts.cbz_watcher` | Definite watcher |
| Script execution argument whose Windows path basename is exactly `cbz_watcher.py` (case-insensitive) | Definite watcher |
| A watcher marker in another token position, or a suffixed marker such as `cbz_watcher_old.py` or `scripts.cbz_watcher.old` | Suspicious; never proves absence |
| Readable, supported command line with no definite or suspicious form | Not a watcher candidate |
| Missing command line, failed tokenization, or unresolved execution position | Incomplete evidence; `unknown` |

For suspicious matching, compare complete token basenames/module names against
an anchored marker grammar: `cbz_watcher` or `scripts.cbz_watcher`, optionally
followed by a suffix beginning with `.`, `_` or `-`. Thus `cbz_watcher_old.py`
is suspicious, while `not_cbz_watcher.py` and a token containing prose about
the watcher are not matches. A definite form wins over additional markers in
that same process; otherwise a marker outside the execution position is only
suspicious. Do not inspect substrings inside arbitrary code or argument text.
Dynamic imports, renamed executables/scripts and wrappers outside these named
legacy forms are outside this detection contract; observation remains
diagnostic and cannot grant writing admission.

The normalized snapshot may carry CIM parent PID evidence. A definite `py.exe`
launcher plus exactly one definite direct `python.exe`/`pythonw.exe` child with
the same execution mode and target count as one logical watcher, displaying
the child PID. Missing ancestry, multiple children, distinct targets or a
two-process ancestry cycle retain ambiguity. This is diagnostic coalescing;
it cannot remove the last definite match, establish console ownership or
authorize control. A Python-to-Python venv redirector pair has not been
measured on this host and is deliberately not collapsed: its fixture remains
`unverified`/ambiguous until a separate measured rule is reviewed.

Initial bounds, for review:

- One observation has a 5-second monotonic deadline, including identity, mutex
  and scan work. A timed-out observation returns `unknown`.
- Observation runs only on demand from `GET /api/watcher`; there is no
  background polling thread. At most one observation is in flight. A blocked call cannot accumulate new
  workers; callers receive a recent completed display snapshot or `unknown`.
- Cap a scan at 4,096 rows, 1 MiB of output and 8,192 characters per command
  line. Overflow, truncation, malformed output, partial visibility or a failed
  enumeration produces `unknown`, with `scan_ok: false`.
- Bound helper lifetime and retained output. Terminate/reap a timed-out owned
  helper; do not detach it or escape the inherited Job Object. A delayed result
  from an expired observation may not publish a fresh cache entry.

PID alone is not console ownership. An optional trusted read-only ownership
snapshot may identify a console watcher only by the matching watcher job,
nonce and exact native process creation/session identity. A missing snapshot,
PID reuse, failed identity check or unrelated job cannot produce `console`.
The native observer does not re-enter admission/JobStore or write the ledger.
M6a cannot create a console watcher; this classification cannot adopt one.

## Projection, provenance and cache

Required fields follow the design: `state`, `owner`, `pid`, `job_id`,
`display_command`, `identity_key`, `scan_ok`. Add `observed_at` (UTC),
`observed_via` (bounded fixed evidence-source names), `cached` and `age_ms`.
An optional `reason` is a fixed diagnostic code, not an exception string.

| Evidence | Projection |
|---|---|
| Stable root, present mutex, complete scan and exact console-watcher identity | `running`, owner `console` |
| Stable root and complete scan with a definite external watcher candidate | `running`, owner `external` (including a pre-M1 watcher without the mutex) |
| Present object without an attributable process, or a suspicious/ambiguous match | `unverified`, owner `unverified` |
| Stable root, mutex absent, complete fresh scan with no definite or suspected candidate and no unresolved console-watcher evidence | `stopped`, owner `none` |
| A required observation failed, timed out or is incomplete | `unknown`, owner `unverified` |

Failure/incomplete evidence takes precedence over a stopped projection. Never
fill in a PID/job ID by guessing. Keep M6a's `display_command` null: it has no
owned watcher launch to display. Return no raw CIM command line, executable or
foreign-checkout path. Error reasons contain no raw paths. The only possible
watch-root authority is the server's WATCH_FOLDER role, never client input.

Completed observations may be cached for display for at most 5 seconds. Keep
their original `observed_at` and provenance; calculate age with a monotonic
clock. Do not stamp cached evidence as a new observation. An expired cache or
an unavailable in-flight result becomes `unknown`. This cache supplies no
admission capability; `watcher_unknown` remains the admission provider.

**Accepted observation window:** a watcher can start after a stopped snapshot
and before a later launch. M6a provides point-in-time evidence, not atomic
exclusion, and performs no launch. A later admission-wiring contract must
explicitly specify fresh probing and any runner re-probe before CreateProcess;
re-probing narrows this window rather than eliminating it. Neither snapshot
proves destination-wide writer exclusion or replaces the accepted writer-gate
and external-writer attestation rules.

## HTTP boundary

`GET /api/watcher` uses the existing Host/session/browser-key gates. It is not
a launcher-secret endpoint. Return 200 with the bounded observation, including
an honest `unknown` result when observation is unavailable.

No query parameters or request body select a root, process or freshness mode;
reject unexpected input before observation. Other methods return 405 with
`Allow: GET` after the existing security gates. In particular, mutation-method
tests supply valid Origin/CSRF credentials to reach 405; missing credentials
retain the earlier 401/403/421 responses. HEAD and OPTIONS gain no alternate
observer path: both return 405 after the applicable security gates, without
starting observation. The endpoint writes no stop request, state or configuration.

No health-route, browser-card or admission-provider changes are bundled.


## Verbatim display DTO (2026-12-11 interface checkpoint)

Agreed in #228 comment 7637006938. GET returns a direct object with exactly
these 12 keys, all present. The separate read-only card PR #235 can develop
against stubs in parallel; it merges after the route. It adds no controls.

| Key | JSON value |
|---|---|
| `state` | `running`, `unverified`, `stopped`, `unknown` |
| `owner` | `console`, `external`, `unverified`, `none` |
| `pid` | positive integer or null |
| `job_id` | string or null (M6a native observation returns null) |
| `display_command` | null in M6a |
| `identity_key` | validated Global M1 mutex name or null, never a path |
| `scan_ok` | boolean |
| `observed_at` | completed observation's original UTC RFC3339 timestamp, or null |
| `observed_via` | array selected from `watch_root`, `mutex`, `cim`; empty if unavailable |
| `cached` | boolean; true only when reusing a completed observation |
| `age_ms` | nonnegative monotonic age of that observation, or null when unavailable |
| `reason` | fixed path-free diagnostic code or null |

Synthetic unknown has null timestamp/age/identity/PID, an empty provenance
array, scan_ok false and cached false. Completed failed observations can carry
a timestamp and be cached honestly. A cached result keeps its original time;
it never becomes an admission capability. No trusted console ownership source
is supplied in this native-only slice: definite candidates are external.

## Bounded implementation and N4 evidence (2026-12-11)

The observer starts one on-demand worker, not a polling loop. Root source read,
physical stat, non-owning mutex probe, process collection and final root recheck
all execute in that worker. A request waits at most five seconds; concurrent
requests use recent cache or return unknown immediately. Expired results cannot
publish. A root/native operation that does not return retains that single slot;
repeated refresh cannot accumulate workers. Shutdown keeps the console guard
until actual worker cleanup settles. No thread is declared cancelled by a
request timeout.

The CIM helper uses the existing JOB_LIST/HANDLE_LIST native primitive and a
private kill-on-close job, with no detach/breakaway or assign-after-birth
fallback. The fixed PowerShell command streams bounded normalized rows; only
Python candidates include command lines. Parent capture retains at most 1 MiB.
On overflow, deadline or cancellation it terminates only this owned helper's
job, proves job zero/root exit and pipe EOF, then closes its handles. Unsettled
native/pipe cleanup retains the worker slot and returns unknown to HTTP. All
other console spawns use close_fds; no broad-inheritance spawn is added while
the helper's restricted native handles are temporarily inheritable.

N4 remeasurement on OfficePC, 2026-12-11, Python 3.11, inside the inherited Job
Object: three fresh contained PowerShell/CIM queries restricted to the fixture
Python PID completed in **1.750, 1.219 and 1.687 seconds**, including birth,
collection, parse and cleanup. All three parsed clear. This is one-PID cold
process feasibility, not a whole-machine latency guarantee. Full enumeration
can exceed the five-second budget and must honestly return unknown. No live
watcher or library root was scanned for this measurement.

## Full-snapshot environment and shutdown limitation (review follow-up)

The first backend candidate's fixture-PID-only N4 timing was insufficient:
its narrowed environment made full CIM enumeration exceed the request budget
on OfficePC. The missing setting is SYSTEMDRIVE. The helper now passes only
SYSTEMROOT, SYSTEMDRIVE, WINDIR, TEMP, TMP and PATH, with a Windows-root-derived
SYSTEMDRIVE fallback. Adding SYSTEMDRIVE alone reduces the full snapshot from
6.532s to 1.734s in the controlled comparison. The real production-launch
witness tools/check_watcher_scan.py records three full snapshots and fails
rather than skips when unknown or over its default 3s target. Final-source
measurements are 1.859 / 1.422 / 1.391s. Those are host-specific measurements,
not permission to relax the five-second deadline or incomplete-evidence rule.
No library/watch root is selected by this diagnostic.

Deliberate fail-closed operator limitation: if root/native cleanup never
returns, server shutdown and its console lock can wait indefinitely. A timeout
cannot safely cancel a Python thread or pretend native handles were released.
The operator may need to end that console process before restarting it; the
private helper job's kill-on-last-close remains the process-death boundary.
No autonomous console termination or admission release is added. Normal
requests remain bounded and repeated checks cannot accumulate workers while
cleanup is unsettled.

## Required witnesses and review evidence

Use temporary roots and contained fixture processes. Inject process snapshots
and failures; a test need not enumerate the operator's live watcher or touch a
production library. No out-of-job fixture process is permitted.

- Source edits with preserved size/mtime cannot retain a stale root; importing
  the watcher, missing/nonliteral source, failed stat, zero identity and root
  drift are witnessed. Local/UNC/mapped/junction aliases share M1's key, with
  host-dependent skips reported rather than counted as passes.
- Native and injected mutex tests cover absent, present, access denied, other
  errors, finally-close and an abandoned-but-still-existing object. The probe
  never waits or takes ownership, and cannot prevent a real contender owning.
- Scan tests cover legacy module/script forms, lookalikes, ambiguous matches,
  missing candidate command lines, malformed/partial output, all three size
  limits, deadline expiry, single-flight saturation and discarded late results.
- PID reuse and unrelated/uncertain ledger evidence cannot grant console
  ownership. No external candidate can receive a control action.
- Provenance/cache tests preserve original observation time and age, refuse
  expired stopped evidence, and prove admission still uses watcher_unknown.
- Route tests cover authentication, unchanged security ordering, 405 methods,
  forbidden root/query/body input, bounded redacted output and no side effects.
- Record named guard mutants for absence/error classification, no-wait and
  handle cleanup, incomplete scans, stale-cache authority, ownership identity
  and route access. Bind review and CI to each exact candidate.

Root/mutex evidence (#230) and process parsing (#231) are merged. The bounded
backend/GET route is the next source PR; the read-only card (#235) develops
in parallel and merges after the route. Start/schema and owned graceful stop
follow separately. The terminate fallback requires its own
watcher interrupt/recovery witnesses before it can be enabled. None of this
claims manual accessibility, detached maintenance acceptance or deployment.
