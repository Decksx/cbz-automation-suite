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
