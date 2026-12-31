# Watcher ownership evidence composition — 2026-12-23

## Scan-kind witness correction

Claude's review of d959e96 found that removing only the definite-kind predicate
survived. Existing non-definite scan cases had no PID, so the independent PID
check refused them. The scan parametrize now also includes suspicious, unknown
and clear evidence carrying the fixture child's matching PID. All three must
refuse before native calls. This raises the composition case count from 35 to
38; production code is unchanged.

Fresh ownership and claim regression: 53 passed in 13.25 seconds. Removing only
scan.kind != 'definite' in memory fails exactly the three new cases; the other
six scan cases pass. The earlier whole-scan-gate control remains historical and
did not isolate this predicate. Diff check passed. Claude owns fresh exact-commit
review, both CI events, connector and pinned merge. The optional bool-PID and
post-runner live() survivors remain low findings as assessed in review 8012780678.

OwnershipReader combines the real candidate/command/source/root reader with
the runner byte-lock reader, exact runner observation, exact child membership
and a definite scan PID. All dependencies are trusted factory inputs, and both
readers must share the same pinned candidate reader. This helper remains
unwired; public DTO projection and observer/factory integration are next.

The command/root layer runs first. No candidate returns None without native
calls. A candidate requires typed definite scan evidence whose integer PID
equals the recorded child PID. The first claim read must prove its byte held.
The runner must be natively alive with exactly the recorded PID, creation time
and session. The child must be a live member of the candidate's exact named
native job, with the full recorded identity. The existing native adapter closes
its query handles before returning; composition retains no process capability.

After native proof, the claim is refreshed and must remain held on the same
file identity. The candidate generation is reread, then the physical root is
rechecked last. A final cooperative deadline/cancellation check discards late
results. Immutable OwnedWatcher contains the bound command/candidate evidence
and claim-file identity. It does not grant admission or stop rights.

Refused or missing proof is never watcher absence. The future DTO integration
must preserve external/unknown evidence and label matching but unprovable
console candidates unverified. Only the source file was rehashed by the command
layer; registry/interpreter reconstruction remains an admission/runner boundary.
The caller must obtain root and scan in the same retained bounded observation,
retain the worker through blocked I/O and cleanup, and never use the display
cache to authorize admission. Point observations can expire immediately.

## Verification

203 tests passed in 14.88 seconds across ownership, claim, command, candidate,
native membership and DAL. Four later dependency/cancellation cases passed with
the claim tests: 50 passed in 3.51 seconds. There are 35 new composition cases,
using real temporary ledger/command/source/root/claim paths with fixed native
results, plus one new final-deadline claim case. Existing native membership
tests include the real two-contained-job fixture; no production paths or live
watcher are used.

Ten process-local controls caught: scan gate removed (6 failures), runner state
(2), runner identity (3), child membership state (3), child identity (3), first
claim gate (1, early-order witness), final claim refresh (2), final generation
gate (1), final root recheck (2), and claim's final live() (1). The last case
closes Claude's #292 nit by advancing only the fixture clock after the final
generation reread returns. Repository runtime files were not rewritten by the
controls. Diff check passed. Full CI remains the gate; no full local suite.

Progress: #292 merged ec49fe9f262ef4cee1530382a1e3bf112f2c68d7. Its tree
7b537782ed4ea882b4d1b815cbce50ff6875e848 independently matches ee468dd.
Claude reports both CI events green, clean connector, 204 local passes and
13/14 controls caught. Board task 281 is done. Fresh exact-commit review, both
CI events, clean connector and pinned merge remain required here. Codex owns
observer/DTO factory integration next. No deployment before board task 260;
draft context PR 314 stays parked for batching.
