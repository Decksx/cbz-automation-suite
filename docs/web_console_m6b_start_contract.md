# M6b: sealed watcher start and exact ownership

Status: proposed for independent review, 2026-12-14 UTC. Documentation only;
no start route, admission permission or watcher launch is enabled by this PR.
Basis: merged M6a backend #236 and card #235, `web_console_v1_design.md`
sections 5, 6, 8.3 and 10; `web_console_m4c_contract.md`;
`web_console_m6a_observation_contract.md`; and the M1/M1b contracts.
The leadership split is agreed in hive #7929.

## Owners and delivery order

Codex owns this contract, sealed-start backend, fresh admission/launch checks
and exact ownership identity. Claude reviews this contract first, then owns
the watcher schema, argv parity and preview/start form against its interface.
Each changed candidate needs fresh independent review and exact-head CI and
connector evidence. Schema/form work may use fixture routes after agreement;
the real Start control merges only after its backend and integrated tests.

This slice starts one watcher through the existing supervisor and runner.
M6c adds owned graceful stop through M1b. Forced termination of a live watcher
still requires the separate interrupt/recovery gate. M6b preserves `wait`
policy: a claimed/running watcher cannot be stopped from the console yet.
The preview/form must state that limitation before confirmation. No UI may
promise Stop, and the manual status check remains independent of admission.
It must also say plainly that closing the console, including using the
desktop Stop CBZ Console shortcut, does not stop its detached watcher. Before
Start rollout, the shortcut's confirmation must not claim all jobs stop when
it stops only the console PID. No helper code is changed by this contract.

## Existing seams and the changes they require

At this baseline, `LaunchRegistry.SUPPORTED_TOOLS` contains only maintenance;
`LaunchSpec` accepts a version-1 seal with three file roles and `wait` policy.
`JobStore.admit` invokes one zero-argument watcher callback and reuses that
boolean across command-file I/O. `Runner.start` reconstructs twice, then calls
`win32.launch` without a watcher-specific pre-birth check. The native display
observer cannot establish console ownership. These are implementation gaps,
not already available start capabilities.

**Preview before Start (added 2026-12-17, comic #275 and the form PR that
follows it).** `GET /api/tools` gives each tool two flags. `launchable` is
`id in SUPPORTED_TOOLS` and alone decides whether the page offers Run.
`previewable` is true for every launchable tool and for the ids in
`tool_routes.PREVIEW_ONLY_TOOLS`, today just the watcher, whose preview route
has its own bounded backend. The page lists a tool when either flag is true.
For a previewable-only tool it shows the whole preview (command, watch folder,
stop limitation), hides the confirmation box, keeps Run disabled and never
sends a run request, even for a click dispatched past the disabled button.
Once Start adds the watcher to `SUPPORTED_TOOLS`, its `PREVIEW_ONLY_TOOLS`
entry is no longer needed and can go in the same change. Previewing admits
nothing, but it does read the real watcher source and roots, so it is live on
whichever console build serves it.

**Staged HTTP delivery (2026-12-22).** The two authenticated Start aliases
land before catalogue activation and exact ownership projection. They call
one supervisor service through RegistryBindings, with fresh admission and
pre-birth proof unchanged. SUPPORTED_TOOLS remains maintenance-only so no
generic registry path can import the watcher in the parent. The watcher page
stays preview-only until the subsequent metadata/browser integration slice;
that UI flag is not an HTTP admission gate. A console serving the new routes
can accept an explicitly authenticated Start POST. This is source delivery,
not desktop rollout or detached acceptance. No new Stop control is provided.

Do not replace the server's callback globally with a fresh negative result:
that would also allow writing maintenance jobs. M6b grants absence authority
only to a registry-verified `tool_id=watcher`, `kind=service`, `readonly=false`,
`dry_run=false`, `effects=[service]` start. Other requests retain the current
`watcher_unknown` policy: dry runs may run, normal maintenance remains refused.
(Changed 2027-01-01 at David's request: a normal maintenance run and a tag push
now take the same fresh absence proof, listed in `watcher_gate.ABSENCE_WRITERS`.)
Read-only tasks may coexist with a watcher; another service, a writing task or
any uncertain row blocks its start under the existing compatibility matrix.

The trusted admission seam must receive the verified request, not browser
classification. A missing/failed fresh gate refuses watcher start. No legacy
zero-argument fallback may accidentally authorize it. The runner gains a
separate trusted pre-create check after final reconstruction; a function name,
gate result or import path in command JSON is never executable authority.

## Schema, preview and immutable binding

Use a reviewed `tool_schemas/watcher.json`, module `scripts.cbz_watcher`,
parser `scripts.cbz_watcher:build_argument_parser`, kind/effects `service`, no
dry-run switch, and stop mode `wait`. The full source parser and current Tk
argv are the parity witnesses; the abridged schema in design section 8.3 is
not a frozen inventory or a current-default measurement.

The M6b schema exposes exactly the Tk watcher set below. The parity witness
is the watcher branch of `apps/cbz_gui.py`'s argv builder plus the source
parser; parser support alone does not make an option a GUI option.

| Parameters | Emitted arguments when enabled |
| --- | --- |
| `series_resolver` | `--series-resolver` |
| `resolver_comix_root`, `resolver_manga_root`, `resolver_quarantine_root` | The corresponding `--resolver-*-root`, only when non-empty |
| `resolver_threshold`, `resolver_refresh`, `resolver_normalize_apostrophes` | `--resolver-threshold`, `--resolver-refresh`, `--resolver-normalize-apostrophes` |
| `ai_decensor` | `--ai-decensor` |
| `ai_decensor_models` | Ordered repeated `--ai-decensor-model` arguments, one to four stages |
| `ai_decensor_archive_dir`, `ai_decensor_reprocess` | `--ai-decensor-archive-dir` only when non-empty, and `--ai-decensor-reprocess` |

Resolver children are active only with series_resolver; decensor children
only with ai_decensor. The four exposed paths use library (comix/manga),
quarantine (resolver quarantine), and decensor_archive (archive directory)
roles. Trim whitespace as Tk does; blank/absent optional paths emit no flag,
so the watcher retains its parser default. Validate the effective trusted
default against the relevant path role without adding that omitted flag.
Round-trip validation must preserve omission, not blindly re-emit argparse's
populated defaults. Unknown keys and supplied inactive conditional values
refuse. Defaults derive from trusted configuration and documented Tk behavior,
not copied historical drive letters.

The threshold is a finite number in the inclusive range [0, 1]; booleans,
NaN, infinity, strings and out-of-range values refuse. Refinement accepted in
the #238 review (2026-12-14): the schema gives it a default of 0.95 rather
than making it optional, because the meta-schema has no optional number and
Tk's select always sends a value. So an omitted threshold resolves to 0.95 and
is emitted as `--resolver-threshold 0.95` while the resolver is on, exactly as
Tk does; null or blank is refused, not treated as omission. The parser's own
default is also 0.95. The form may offer Tk's 0.95/0.97/0.99 presets.
Accepting other finite in-range numbers is a deliberate validation/interface
extension over Tk's select widget; Tk's builder itself passes any non-empty
threshold text without checking it.

An explicitly empty `ai_decensor_models` list refuses at the API. The form
expresses "no stage selected" by omitting the key, which resolves to
`[black_bars]` as described below.

Tk's stage builder stops at the first `None` and silently de-duplicates its
selected prefix. The web form also ends optional-stage selection at the first
None, serializing only that prefix as an ordered model list; None is not an
API model value. Deliberate divergence: the backend refuses repeated stages
instead of silently de-duplicating them. More than four stages also refuse.
When decensor is enabled with no stages selected, resolve to `[black_bars]`
and emit that stage, matching Tk's fallback. Allowed stage names remain the
parser's black_bars, transparent_black, white_bars and mosaic.

Every other parser option is omitted from M6b argv, exactly as Tk does:
processing/review/general quarantine roots, Camelia root/interpreter, decensor
backup directory, readiness options and both number-style options. Their
trusted parser defaults stay in effect; exposing one later requires a separate
reviewed extension and any necessary path role. In particular, M6b does not
emit `--number-style-registry`. `--stop-file` is reserved and omitted too;
browser input cannot choose it. M6c will specify its job-bound derivation and
seal before that argument is introduced.

Preview validates paths and builds canonical argv with the existing builder;
it does not acquire the watcher mutex, scan processes, admit a row or launch.
It also binds the existing trusted watch root, read from the sealed watcher
source without importing that script for root discovery. Require positive
physical directory identity, resolve aliases as M1 does, and require a stable
source/root recheck. Never create a missing root or substitute another path.
Potentially blocking root reads use the bounded worker discipline below.

Watcher seals use a distinct version 2, retaining the three existing file
roles (interpreter/source/registry), environment, canonical arguments, cwd,
outcome identity and wait policy. Add exactly one service-specific member:

```json
"watcher_start": {
  "version": 1,
  "root_identity": [123, 456],
  "identity_key": "Global\\CBZWatcher-7b-1c8",
  "policy": "watcher-start-v1"
}
```

The example integers are illustrative. Both are strictly positive, bounded
Python integers under M1's identity rule; the key must derive from them. The
source file seal already binds the WATCH_FOLDER literal. No extra source path
or root from the browser is authoritative. Missing/extra binding keys, a bad
key or a mismatched root refuse. Maintenance version-1 seals and existing
command envelopes remain byte-compatible; no historical command is rewritten.
The sealed watcher mapper is `watcher-exit-v1`, not maintenance's mapper.

Admission rebuilds this seal from trusted current inputs and compares its
digest with the preview. Source/schema/interpreter/environment/argv or physical
root changes require a fresh preview (`PREVIEW_STALE`); preserving size/mtime
does not preserve a source seal. An unavailable root refuses, never falls back.
The existing immutable command and its digest bind the entire version-2 seal.
Runner reconstruction validates the same extension before any native birth.

## Fresh absence at admission and again before birth

The server and runner must each perform a NEW complete observation for this
start. Neither may call `WatcherObserver.get()` for authority, accept a display
DTO/`cached=false` supplied by a caller, reuse preview evidence, or read a
previous negative result from disk. Use the reviewed M6a root/mutex/CIM/recheck
semantics and limits, through a private fresh-operation interface. Start needs
all of: unchanged sealed root identity, absent mutex, complete clear scan,
no unresolved owned service, and an unexpired successful observation. Every
other result, including present-but-unattributed mutex, incomplete/ambiguous
scan, busy worker or timeout, refuses with `WATCHER_RUNNING` and a fixed reason.

Admission sequence, under the existing pinned-home/admission OS exclusion:

1. Rebuild and verify the preview-bound service request; check holding rows.
2. Prepare/fsync/read back the immutable command as today. No row or runner
   exists yet; a refusal may leave a private orphan directory for existing
   reconciliation rules, never a reusable admission or launch capability.
3. Perform the fresh bounded observation after that potentially slow I/O,
   check its root against the seal and its local monotonic deadline, then
   recheck compatibility and commit the admitted row. No filesystem hash,
   fsync or scan runs inside the SQLite write transaction. Evidence is local
   to this attempt and cannot authorize a second admission.
4. Spawn the existing fixed runner once. An unconfirmed spawn returns its
   admitted job ID and retains reconciliation ownership; never retry birth.

Runner sequence, retaining its exact live runner claim:

1. Read the immutable command, reconstruct/validate its seal, set up logs,
   and repeat the existing final command/registry/file checks.
2. Perform a separate fresh bounded observation against the sealed root.
   Recheck claimed generation, stop-before-birth intent and home/claim identity
   immediately before creation. Require that observation's deadline has not
   expired; do not insert slow command setup after the final observation.
3. Make at most one existing `JOB_LIST`/`HANDLE_LIST` native launch. No suspended
   fallback, assign-after-birth, breakaway or shell-selected executable.
   Set attempted-birth fencing before the native call, as today.

Pre-birth refusal is permitted only while no child is proven created. Once
birth is attempted or ambiguous, retain the existing running/uncertain and
receipt rules; a clock expiry or failed identity write cannot claim no birth.
Do not clear admission on lost HTTP connections, log loss or display refresh.

Each fresh/root-binding request has a five-second monotonic observation budget,
including root/source I/O, native scan and recheck. Busy/unsettled work refuses
rather than queuing. Display and server-side fresh checks share one bounded
observation execution slot; fresh mode ignores cache and never takes an old
result. A blocked worker or helper cleanup retains that slot, discards late
results, and cannot accumulate replacement threads. The detached runner owns
one corresponding pre-birth slot for its one claim; it cannot relaunch itself.
Cancellation, helper containment and shutdown retain M6a's fail-closed cleanup
rules. No new thread-cancellation or out-of-job testing capability is added.

These checks narrow a window; they do not atomically exclude external starts.
M1 in the actual watcher is the final exclusion for M1-capable contenders, and
the ledger serializes console service starts. A pre-M1 legacy watcher starting
after the final scan is outside atomic M1 exclusion; this contract does not
claim otherwise or prove destination-wide writer exclusion. Renamed/wrapped
watchers retain M6a's documented detection boundary.
M4c's accepted check-to-import window also remains: a source hash does not
freeze the bytes Python later imports. No new atomic check-to-execution
guarantee is claimed by this seal or the additional observation.

## Exact owned identity and honest status

Record native creation evidence only from the contained launch: job ID, nonce,
command/seal/root binding, runner PID/FILETIME/session and child
PID/FILETIME/session, plus the derived native job name. Use the existing job
row/immutable command, runner lock and native proof; a new `watcher.json` is
deliberately deferred because a second mutable record supplies no authority.
The ownership projection is reconstructed, never adopted by PID, command text,
an external JSON file, an instance-lock handle or a matching path alone.

Extend a read-only native adapter to prove the exact child's live identity and
membership in that exact same-session native job. A present named job or a
positive active-process count alone is insufficient. Query handles are closed
and never retained as a control capability. Missing rights, inaccessible job,
PID reuse, session mismatch or a changed ledger generation cannot yield console
ownership. Preserve uncertainty/active service admission until existing native
exit/job-zero/receipt rules prove completion.

GET /api/watcher retains its exact 12-key DTO and display-only cache. A trusted
bounded ownership reader supplies an immutable candidate snapshot from the
pinned console home, a bounded read transaction and a consistent job/nonce/
command generation. The native observation worker never acquires admission
exclusion or calls JobStore mutation/claim/recheck methods. Ownership must be
revalidated against native identity/membership and the definite scan PID before
publishing `running`, owner `console`, and its job ID. Re-read the candidate's
generation/home identity after native proof and recheck the root last, within
the same observation deadline. A changed candidate cannot publish console
ownership. A matching but unprovable console candidate is unverified; otherwise
retain the external/unknown classification justified by the native evidence.
A conflicting, absent or
unprovable candidate cannot turn external/unknown evidence into console proof.
No write to the ledger or ownership file occurs during a status request.

`display_command` remains null in this DTO; the existing job detail owns the
sealed command display. Only an exact native process/scan match is attributed:
Python redirectors/wrappers without a separately measured attribution rule
remain unverified rather than guessing which descendant is the watcher.
Process-created/ledger-running is not a watcher readiness or M1-acquisition
handshake. Before matching evidence appears, status must remain honest.

Exit 3 from M1 means `failed` with fixed `WATCHER_ALREADY_RUNNING` diagnostic,
not a new terminal state or a pre-birth refusal. Exit 0 maps to succeeded;
other codes map to failed. The runner still requires root exit, job zero and
log/receipt completion. It never terminates a live writing root because of a
UI request or log failure. Existing cleanup after proven root exit is unchanged.

## HTTP and form contract

All routes retain existing Host/session/browser-key and POST Origin/CSRF gates.
The launcher secret is not Start authority. No query selects a watch root,
process, executable, ownership record, freshness flag or admission result.

| Route | Request | Result |
| --- | --- | --- |
| POST /api/tools/watcher/preview | `{params}` | seal_digest, display, dry_run=false, readonly=false, effects=[service], stop.mode=wait, watch_folder (display-only string) |
| POST /api/watcher/start | `{params, seal_digest, confirm_normal_run: true}` | 202 `{job_id}`, optionally spawn=unconfirmed as today |
| POST /api/tools/watcher/runs | Same start body | The same start service, not an alternate admission path |

The watcher preview's required `watch_folder` is a non-empty absolute directory
path string: the trusted root reader's M1-resolved path for the same physical
identity bound into that preview's v2 seal, after bounded discovery and root
recheck. It is the effective directory, not the source filename, an editable
parameter, an identity key or freshness evidence. An unavailable root refuses
preview; do not substitute an empty/unknown path or a caller-provided value.
The form renders this field as read-only text, never HTML.

This is a watcher-preview-only response extension. The browser never sends
`watch_folder` back: both Start aliases accept exactly the request keys in the
table and rebuild the trusted root binding independently. Supplying the field
at the top level or inside params refuses, including if it equals the displayed
value. The existing maintenance preview and 12-key watcher status DTO do not
gain a path member. Displaying the path grants no Start or admission permission.

The explicit confirmation refines the abridged design's Start request and
matches M4c's existing service/writing verification seam. JSON requires exactly
those keys; strings/truthy values do not count as true. Unsupported methods on
Start are 405 with Allow: POST after applicable security gates; unexpected
query/body keys refuse before observation. Parameter validation uses 422 and
the existing errors list. Split trusted refusal codes rather than guessing
which cause an old combined compatibility error meant:

- 409 WATCHER_RUNNING: required fresh absence is not established;
- 409 INCOMPATIBLE/JOB_UNCERTAIN: holding ledger rows refuse admission;
- 409 PREVIEW_STALE/CONFIRMATION_REQUIRED: preview/explicit intent missing;
- 409 LAUNCH_ENVIRONMENT: restricted parent refused before admission;
- 503 TOOL_UNAVAILABLE: unavailable trusted service/storage, without claiming
  a possibly admitted/spawned job never existed.

No new watcher Stop endpoint is enabled. Existing pre-tool stop can still win
an admitted-but-unclaimed job; claimed/running jobs retain NOT_STOPPABLE.
M6b supplies no stop file or forced process action. The form must show the
effective readonly WATCH_FOLDER, preview, explicit start confirmation and job
link; it cannot infer Start permission from a green card. Failed/uncertain
responses and rapid clicks must not automatically submit again.

## Required implementation and review witnesses

Use only temporary state/intake/library roots, contained fixture processes,
fixed snapshots and explicit barriers. Never launch the real watcher against
production data or escape the test host's Job Object. Actual detached acceptance
is operator-run, using the existing supported detached-host procedure.

- Schema/argv parity against the actual Tk set and parser; omitted CLI-only
  flags and blank optional paths, validated effective defaults without forced
  emission, conditional fields, finite bounded threshold and path policy.
  Pin first-None truncation and black_bars fallback, and the intentional
  duplicate-refusal divergence; the naming-registry flag stays omitted.
  No browser stop-file/executable/root override; no import side effects for
  watch-root discovery. All launch-affecting fields round-trip under the seal.
- Version-2 binding rejects changed source/root/schema/interpreter/environment,
  including edits preserving metadata and alias/root replacement. Existing
  maintenance version-1 seal/command fixtures remain valid and unchanged.
- Fresh checks at BOTH admission and birth: cached stopped evidence, forged
  booleans/DTOs and preview evidence cannot authorize. Flip absent to present,
  clear to suspicious/unknown, root identity and deadline with explicit events.
  Bypass each fresh gate independently and require a failing witness.
- A stalled root/scan/fsync or late helper result cannot authorize later work,
  spawn another worker or falsely record a pre-birth refusal. No native birth
  on refusal; one native birth at most on accepted/unconfirmed paths.
- Two console starts serialize; M1 external contender wins the post-scan race
  and the child exits 3 without a second owner. Missing/denied mutex and legacy
  scan visibility fail closed. Test both HTTP aliases and direct submit/runner
  seams; none bypass the guard. Normal maintenance remains incompatible even
  when a watcher-start fresh probe would return clear.
- Exact ownership rejects reused PID, wrong nonce/session/native job, missing
  membership, changed command/root and multiple candidates. Restart does not
  adopt an external process or relaunch a holding service. GET remains bounded,
  read-only and independent of the admission lock; cache still grants no rights.
  Hold admission during a blocked fresh check and prove GET /api/watcher stays
  responsive without acquiring that exclusion.
- Real authenticated route + temporary fixture watcher + browser preview/start
  integration; denied/expired security never reaches admission. No live Stop
  policy, extra child spawn or production-library operation is introduced.
  Watcher preview displays the resolved `watch_folder` from the sealed binding
  as read-only text; it is absent from Start requests and cannot override the
  root even when a forged value matches the display. Missing/unavailable roots
  refuse preview. Maintenance preview and the watcher status DTO stay unchanged.

Mutation-check those guards and report each exact head and partial/host-dependent
result. A passing documentation PR does not satisfy these runtime witnesses.
Claude's contract approval is the implementation handoff, not a deployment or
permission to launch an operator-owned production watcher.
