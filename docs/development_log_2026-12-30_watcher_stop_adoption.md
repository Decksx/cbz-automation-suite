# Exact-claim Stop-intent adoption primitive — 2026-12-30

adopt_stop_intent validates one narrowly defined transition from the trusted
runner's complete pre-intent row to its next generation. It requires the same
claimed/running state and exactly one version increment. Only stop_requested_ms
and updated_ms may also change; both must equal the accepted request time, which
cannot precede the previous update. All other row fields must be identical.

The store's existing _claimed_row authenticates the live retained claim, its
physical lock file and exact runner identity before and after bounded command
I/O under admission exclusion. The command must match the ledger/digests and
pass the watcher-only v3 graceful policy. Selected-path privacy is checked again
after reading it. A full final row comparison prevents acceptance after a row
change during command validation. The function returns the new complete row.

This is an internal adoption primitive, not yet wired into Runner. It does not
change the owner's in-memory version automatically, write an event or signal,
acquire a new claim, supervise a child, reconstruct source files, or release
admission. The prior snapshot is trusted runner state, never browser JSON. It
validates the exact row delta; it does not re-audit historical intent events.
Public Stop and production v3 selection remain disabled until delivery and
receipt integration can handle intent across claim, birth and finalization.
Neither a claimed row nor this read is positive no-child proof.

Next: wire adoption into the runner's claimed/running transitions together with
retained signal delivery, then integrate receipt protocol v2 and pre-birth
proof. Ordinary version/state changes must continue to fence the runner.

## Evidence

Adoption, existing intent and JobStore checks: **97 passed in 28.92 seconds**.
The adoption file has 27 Windows cases. A final cleanup-only adjustment makes
the privacy fault restore its patch even under a failing mutant. That control
now has one assertion failure and no teardown error. The new file's final rerun
after that adjustment gives **27 passed in 9.80 seconds**. Diff check passes.
No full local suite was run. Every fixture uses private temporary state and a
current-process runner claim, with no watcher/native birth.

Seven process-local controls are caught (runtime files are not rewritten):

| Removed check | Failures |
| --- | ---: |
| Complete-row comparison | 3 (update time, outcome, child identity) |
| Final comparison after command I/O | 1 |
| V3 requirement | 1 |
| Watcher classification/policy | 2 |
| Final privacy check | 1 |
| Nondecreasing request time | 1 |
| Live exact claim validation | 1 (closed claim) |

Tests also cover no intent, skipped generations, nonce/runner changes, missing
request time, command corruption, already-adopted snapshots and invalid input.
Digest-consistent wrong-policy cases first prove ordinary command validation
accepts the bytes, so the policy controls are not masked by digest refusal.

## Verified merge and rollout currency

Base #303 merge is f85a02f8cfd6fc53bcf945c5fc21addf65af16e0, parent d21b996
(#304). The binary diff of f85a02f's own change is independently byte-identical
to d2ed8bb..3d7e8a3. Claude reports both exact-head CI events green, a clean
connector, no threads and 11/11 non-equivalent mutants caught; board 292 is done.
The three SQL defense-in-depth controls remain layered as recorded in #303.

The pending 260/285 line in hive #8914 is stale. Both tasks were completed per
Claude #8906 and independently verified in #8909: Stop-CbzConsole.ps1 explains
that jobs and the watcher keep going, static PowerShell parsing has 0 errors,
and both board tasks are done. Claude owns desktop deployment and its receipt.
Clearing that prerequisite is not a deployment receipt or graceful Stop rollout.

Fresh exact-head peer review, both CI events and clean connector remain merge
gates for this new primitive. Task 273 remains in progress.
