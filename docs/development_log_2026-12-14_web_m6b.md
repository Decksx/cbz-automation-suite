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
