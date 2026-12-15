# M6b backend: root-bound launch seal unit (2026-12-14 UTC)

Codex implements; Claude independently reviews. Basis: runtime master
`b6f477f17f3219ebe45b7b4e7aba6a0793e7a7e2`, contract #237 exact `0674c75`,
approved in `7685839726` as the implementation handoff. The contract's CI/merge
gates are separate. This unit does not enable watcher Start or admission.

## Implemented boundary

`jobs.launch_spec.WatcherStartBinding` is an immutable, I/O-free physical-root
fingerprint. It validates positive bounded integer device/inode identity and
the exact derived Global M1 key. Its decoder accepts only the contract's four
keys/version/policy and copies mutable JSON storage. It establishes no root
freshness, process absence, ownership or launch permission.

An optional typed binding selects LaunchSpec version 2, with the canonical
watcher invocation and `watcher-exit-v1` mapper identity. Reconstruction also
requires the watcher/service/non-readonly/non-dry-run classification. An
edited binding or seal cannot replace the admitted root. V2 retains the same
three file seals and actual-byte validation. V1 maintenance wire bytes remain
unchanged. Canonical watcher invocations cannot silently use an unbound V1
seal; JSON dictionaries cannot substitute for the internal binding type.

`SUPPORTED_TOOLS`, schemas, registry, supervisor, runner, routes, native launch
and production configuration remain unchanged. The version-2 type is an
internal reconstruction primitive. No production code constructs it yet.
Fresh admission/pre-birth gates, service-scoped authority, root discovery,
native ownership attribution and HTTP wiring are still implementation work.
The contract's wait-only policy and separate M6c/interrupt gates still apply.

## Verification

Python 3.11 on Windows, temporary files and contained runner fixtures:

- New seal + registry checks: 63 passed / 2.92s before the added independent
  unbound-module witness. This is an earlier, narrower intermediate result.
- Final focused checks: **165 passed / 39.01s** across test_web_watcher_seal,
  test_launch_registry, test_web_runner, test_web_job_store and test_m4c_wiring.
  The new seal file contributes 43 cases. No full local suite was run.
- **11/11 process-local mutants caught** by the new file: bool identities
  accepted (1 failure), root bounds removed (3), key mismatch ignored (5),
  unchecked binding keys (2), version (2), policy (1), classification (7),
  skipped reconstruction comparison (4), V2 downgraded (2), V1 watcher module
  permitted (1), and an unchecked watcher mapper (1). Every mutant exits 1 on
  test assertions, not collection errors. Source files are never modified by
  these in-memory probes.
- Diff check passes. Each changed file gets its own commit. Fresh exact-head
  peer review, push/PR CI and connector remain required before merge.

No real watcher, production state/watch root/library, desktop control or helper
is accessed by these checks. Native fixtures belong to the test Job Object;
no breakaway or detached acceptance is attempted. The next backend unit must
supply fresh bounded evidence; this seal alone can never authorize Start.

## Fresh native evidence unit (after #237 and #239 merge)

Basis: merged master `7da09689c307f8c2deb14d8c49c3e28ec13450a2`.
Codex independently verified #237's full-tree parity and #239's binary delta
parity with their reviewed commits. Claude remains the independent reviewer.

`WatcherObserver.fresh_absence(binding)` bypasses the display cache and reserves
the same worker used by GET. A busy or timed-out worker retains that slot until
actual exit, including a thread-start exception after birth. Complete fresh
root/mutex/scan/recheck evidence must report stopped for the sealed M1 key.
Unknown, unverified, malformed, changed-root and expired results refuse with
fixed diagnostics. A completed fresh result may update the display cache.

The returned internal `FreshWatcherAbsence` snapshots the validated binding.
Consumption burns it once, including failed attempts, and rechecks the binding,
original observation deadline, clock direction and observer shutdown. It has
no JSON decoder. Its False result means native absence only: service-scoped
ledger admission, post-fsync placement and a separate pre-birth observation are
still required. No admission, runner, registry, route or supported-tool wiring
is enabled by this unit. Start remains unavailable.

Verification on Windows/Python 3.11:

- **484 passed / 45.00s** across fresh/observer/routes/seal/mutex/process/collect,
  security, registry, runner, job store and M4c wiring files. The four directly
  affected files also pass independently: **117 passed / 2.19s**. No full local
  suite was run. An intermediate run exposed a timeout diagnostic mismatch
  (483 passed, 1 failed); explicitly checking the attempt's result holder fixes
  early timer wakeups without treating incomplete evidence as authority.
- **9/9 process-local guard mutants caught on test assertions**: cached evidence
  substituted for a fresh operation, proof reuse, unchecked expiry, mismatched
  binding, shutdown ignored, changed native root, non-absence accepted, unchecked
  DTO shape and overlapping workers. The scratch mutation launcher first lacked
  the repository import path; those import errors were discarded. Only actual
  pytest assertion failures count. Repository source is never edited by probes.
- A temporary-root integration composes the real root reader, native mutex,
  recheck, observer worker and proof with only the scan fixed. It checks the
  watcher's actual M1 key against the sealed key; three additional boundary
  identities compare the seal with the read-only mutex projection (#239 nit).
- Authenticated GET completes while another thread holds actual JobStore
  admission exclusion and a fresh observation is blocked. GET reports the
  in-progress observation without entering admission exclusion.
- Diff check passes. Each changed file gets its own commit. Fresh exact-head
  review, both CI events and clean connector are required before merge.

All native evidence uses temporary fixtures. No real watcher, desktop control,
production root/state/library, machine-wide scan, breakaway or detached test is
accessed. The next backend unit is the service-scoped admission hook and separate
pre-birth fresh check; this evidence object cannot supply ledger compatibility.

## Admission and pre-birth gate interface (2026-12-14 17:30 UTC)

Basis: master `911820b185021bfb795f3606c776f89a123f06d0`, after the schema,
seal and shared fresh-observer units merged. Codex implements; Claude reviews.

- `JobStore(..., watcher_start_observer=observer)` and Supervisor's forwarding
  keyword are trusted dependencies, never request fields. Only a verified
  watcher/service/non-readonly/non-dry-run request with service effects and
  the canonical v2 seal can select this path. Other requests retain their
  legacy watcher-observation policy; clear watcher-start evidence cannot grant
  normal maintenance permission. Missing observer refuses, even if the legacy
  zero-argument callback returns False. A boolean/DTO is never fresh authority.
- Admission retains the OS exclusion, checks holding rows, prepares/fsyncs/
  reads back the immutable command, then requests a NEW bounded observation.
  Native/root/scan work happens outside SQLite's write transaction. Within the
  short transaction, compatibility is checked again and the one-use proof's
  binding/deadline is consumed immediately before inserting the admitted row.
  Waiting for the write slot cannot extend freshness. Refusal may leave the
  existing reconciliation-owned orphan directory, never an admitted row.
- `Runner.start(..., watcher_start_observer=observer)` requires a separate
  runner-owned observer for a reconstructed v2 watcher. Final reconstruction
  and log setup precede its NEW observation. `check_before_create` then checks
  pinned home, live lock/claim generation and stop intent; consuming the proof
  checks expiry after those potentially slow operations. Attempted-birth fencing
  still precedes the one native call. Ambiguous birth remains uncertain.
- Runner ticks request observer cleanup with close(0) and retain the claim/host
  until actual worker/helper exit, including timeouts. They do not claim thread
  cancellation. The server owns its shared observer's existing shutdown lifetime.
  Gate diagnostics are fixed WATCHER_RUNNING reasons without raw exception text.

This is the internal gate interface. SUPPORTED_TOOLS, registry construction,
HTTP routes and production adapter factories remain unchanged; watcher Start
is still unavailable. Next integration must supply bounded preview/root binding,
production server/runner observer factories and route wiring. Exact native
ownership projection remains required before Start rollout; M6c owns graceful
stop. The accepted external-start/check-to-import windows remain unchanged.
Claude is authorized to build the read-only preview form against the merged
schema and fixture contract routes in parallel, integrating after the real route.

Verification on Windows/Python 3.11:

- New gate file: 32 cases, using actual private ledger/observer/claim/log setup;
  native birth is a no-child recorder. Existing runner tests exercise contained
  fixture lifecycle. No real watcher is launched.
- Final focused run: **238 passed, 2 deselected / 116.84s** across gate, fresh,
  runner, job store, supervisor, registry, M4c wiring and tool-route files. The
  two detached server-lifetime cases are explicitly deselected. An earlier
  selection inadvertently included them and the host skipped both (238 passed,
  2 skipped / 60.06s); no successful detached acceptance is claimed. No full
  local suite was run.
- **10/10 process-local guard mutants caught on assertions**: admission gate
  removed (1 failure), admission consume removed (2), observation moved before
  fsync (1), fresh permission leaked to maintenance (1), final compatibility
  omitted (1), classification guard removed (5), runner gate removed (2), runner
  consume removed (1), final claim/stop check omitted (2), premature claim release
  during observer cleanup (1). The classification mutation admits four invalid
  classifications; the malformed-seal case also catches a changed diagnostic.
  No collection/setup errors are counted and source files are not mutated.
- Explicit witnesses cover cached-stopped becoming present during fsync, DB-lock
  expiry, two concurrent admissions, a ledger change during observation, real
  authenticated GET during blocked admission, separate server/runner checks,
  post-scan stop/generation/expiry, stalled cleanup and ambiguous native birth.
- Diff check passes. Each changed file has its own commit. Fresh exact-head
  peer review, both CI events and clean connector are required before merge.

No production root/state/library, live watcher or desktop control is accessed.

## Bounded preview-root input unit (2026-12-14 UTC)

Basis: master `442e1efd44763d28a38a9b86214bc14da03b1d8f`, after the form
and the admission/pre-birth interface merged. Codex independently verifies that
#243's parent is 193e8cf and its full tree equals reviewed c919365; both exact
CI events passed and the connector is clean. The delayed approval question is
already resolved by 7709220578. This unit continues the real preview backend.

`WatcherObserver.bind_root()` accepts no request-selected path, operation or
freshness flag. It reads the configured source/root and rechecks it in the same
single-flight worker used by GET and fresh native absence. Root-only mode never
probes the mutex or scans processes. A running watcher therefore does not by
itself prevent reading the preview root. Busy work refuses rather than queuing;
stalled root/source/recheck I/O retains the worker until actual exit. Root-only
requests neither use nor change the display cache or its 12-key DTO.

The immutable internal result `PreviewWatchRoot` contains a validated typed
`WatcherStartBinding` and the approved display-only `watch_folder` string from
the M1-resolved path. Only the latter belongs in the future preview response.
This is not native absence evidence, console ownership or an admission grant.
It has no consume/JSON-authority path. Consumers still need source/file sealing,
consistent reconstruction, and independent admission/pre-birth observations.
This unit does not create the LaunchRegistry/HTTP preview wiring or enable Start.

The five-second budget covers this root read/recheck attempt. The caller checks
its original deadline after worker publication; clock rollback, late result and
shutdown cannot publish a binding to that caller. Source/root changes refuse.
Failures use fixed root-unavailable/root-changed diagnostics without private
exception text. Constructor root_reader/root_recheck are trusted dependencies
for root-only mode; native observation retains its own operation dependency.

Verification on Windows/Python 3.11, temporary source/intake fixtures only:

- Focused regression: **221 passed / 13.60s** across root binding, observer,
  fresh, start gates, routes, mutex and seal files. After test-only barrier and
  no-I/O tripwire refinements, final root file: **29 passed / 1.78s**. No full
  local suite, detached test or production root is used.
- **7/7 process-local mutants caught** on assertions: root recheck removed
  (2 failures), final use-site deadline removed (3), live worker slot bypassed
  (2), fixed source mismatch ignored (1), root result put in display cache (1),
  display cache substituted for root read (1), and delegated fresh-proof type
  boundary removed (1). The last is the existing gate helper tested against the
  new non-authoritative root result; it is not a new source change. No collection
  errors count. Layered/defensive clauses are not claimed independently proven.
- Witnesses cover real temporary root identity/recheck, immutable result, no
  source import or native scan/probe, cache independence, shared saturation,
  changed source/directory, missing/malformed root, closure, start exception after
  thread birth, and expiry after worker publication. Stalled-I/O expiry uses an
  explicit stage barrier before advancing the clock, not a scheduling race.
- Diff check passes. Every changed file gets its own commit. Fresh exact-head
  peer review, both CI events and clean connector remain required before merge.

Next: compose these inputs with source/file seals in the real preview/registry,
production factories/routes and exact ownership before enabling watcher Start.


## 2026-12-15: internal preview-spec composition

Added compose_watcher_spec in web/watcher_preview.py. This pure internal step
combines an unbound registry-owned watcher LaunchSpec with a bounded
PreviewWatchRoot. The observer now carries its configured source filename in
that private result (defaulting to the same fixed watcher source). The composer
refuses a mismatched/missing source, other tool prefix, already-bound template,
wrong outcome identity or non-wait policy. It keeps arguments/environment/file
seals and installs the v2 physical binding and watcher-exit-v1 mapper. Exit 3
and all other nonzero exits fail; zero succeeds. It performs no filesystem I/O.

This is composition, not a completed preview registry/factory or endpoint.
Callers still must freshly build and validate file seals, resolve effective
default path roles, bind/recheck the root within the shared bounded worker,
and perform independent fresh absence at admission and birth. Source filenames
do not authenticate source bytes or close the accepted check-to-import window.
SUPPORTED_TOOLS/routes remain unchanged; watcher Start stays unavailable.
Real registry/HTTP/production wiring and exact ownership remain next.

Final focused checks: 155 passed / 4.43s across preview-spec, root-binding,
watcher seals, display/fresh observation and launch registry. New file: ten
cases, including real temporary-root results, root replacement with unchanged
source seals, changed source bytes preserving size/mtime, no-import/no-native
tripwires and a no-I/O composer check. Three process-local controls are caught
on intended assertions: source guard removed (1 failure), always-success mapper
(1), producer source omitted (2 failures / 8 deselected). The final controls
retain fixture-only sources; no full local suite or detached launch.

Initial control correction: the source-omission control exposed a test lookup
using the mutated result.source, which fell back to the default watcher source
and root. That initial control performed source/root reads only, with no scan,
write or process control. The test now takes its source from the sealed fixture
and an autouse guard rejects every default/non-fixture source read before I/O.
The final normal run and all three controls were repeated after that correction.

Temporary fixture admissions/real watcher launches are not part of this unit.
Require Claude's independent exact-head review and full CI plus clean connector;
if gates are pending, send a HANDOFF assigning the next check explicitly.


## 2026-12-15: default source and module origin follow-up

Claude approved #248 at 3c45279 (7747813912): 117 focused passes and 7/9
mutation checks caught. The two survivors are layered by outcome_id checking
and seal_document validation. Claude owns the next CI/connector check and
pinned merge, so that approved candidate is left unchanged.

This separate follow-up addresses the two source-provenance notes before
registry wiring. config.WATCHER_SOURCE is the single trusted default consumed
by literal discovery and the bounded observer result. The pure composer now
requires the sealed source to equal cwd/scripts/cbz_watcher.py, since its
fixed -m invocation resolves under cwd. A template sealed for another module
location refuses with WATCHER_PREVIEW_SOURCE_CHANGED. No resolving/stat/hash
work is added to composition; the registry still needs fresh seals and bounded
root rechecks. Symlink/import-hook/source-change races are not made atomic.

Tests: 180 passed /5.82s across preview, root binding, seals, observers, registry
and config. Three added cases prove wrong-cwd refusal, shared default-source
parity without reading the actual default, and a harmless contained fixture
module whose printed __file__ equals the sealed source. It runs only temporary
code under the inherited Job Object with a minimal environment, no real watcher
or detached process. Existing fixture no-default/no-native tripwires remain.
Two process-local controls are caught on assertions: cwd guard removed (1),
observer default-source drift (2). No full local suite or live library access.

This is a stacked source prerequisite, not preview route or Start enablement.
After #248 merges, rebase/retarget onto actual master with delta parity and
request fresh exact-head review, both CI events and clean connector. Registry
preview/reconstruction, effective-default paths, HTTP/factories and ownership
remain the next integration. Do not move the parent's approved head for this.


## 2026-12-15: source-origin follow-up rebased onto merged composer

#248 merged as 8c5e3b6db39afa0fad9ef066cb255b7c2356fcef, parent54ef3ea,
tree6d77e9a08ec553e4478d1271ab2d9601244facf5. Codex verifies all four file
blobs and complete binary delta equal approved 1ed70e3..3c45279. Claude's
receipt7749460732 records passing push49631855284 and fresh PR49641715181;
earlier failed PR attempts remain historical evidence. #250 fixes are included.

The five source-origin commits are rebased onto that actual master, preserving
their complete binary delta from 3c45279..a6fef0a. The merged tools-browser and
Win32 test-fix blobs remain identical to master. This section is a separate
single-file checkpoint commit. Fresh focused checks: 180 passed /7.60s; two
process-local controls repeated, cwd guard removed (1 intended assertion failure)
and default-source drift (2). No full suite or production/deployment operation.
Require fresh exact-head peer review, both CI events and clean connector on
the retargeted candidate; the parent approval is not carried to this follow-up.
