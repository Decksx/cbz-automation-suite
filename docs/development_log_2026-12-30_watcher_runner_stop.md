# Running-v3 Stop dispatch and retained supervision — 2026-12-30

## Review follow-up: no-intent natural exit and refresh guards

Claude's review at 50c577e caught 9/12 controls. Three new witnesses pin the
survivors. A real contained Python module in a temporary scripts package runs
through v3 admission/start, is held alive for an actual unchanged refresh, and
then exits without any Stop intent. The test requires stop_delivered to remain
false before and after exit, succeeded state, and a real v1 receipt whose Stop
flags are both false. Native zero and complete durable logs are asserted. Only
the bounded watcher-absence adapter is a fixture; no production watcher launches.

An initial store.get snapshot followed by a row change before the live-claim
read must raise STOP_REFRESH_FENCED. A non-running, no-intent wait-policy refresh
must also enter STOP_OR_STATE_RECHECK_REQUIRED. V3's _refresh already fences
non-running rows before that collector branch; the branch remains necessary for
legacy wait refresh, so its direct worker-result witness is retained.

Fresh new-file run: **13 passed in 6.93 seconds**. Removing each guard fails
one named case: unchanged refresh invents delivered=true, final row comparison
removed, and collector non-running state check removed. These controls do not
rewrite runtime files. Runtime bytes remain identical to 50c577e. Diff check
passes; no full local suite was rerun. Previous broad/native counts below remain
attributed to that unchanged runtime, not relabeled as new measurements.
Fresh exact-head review, both CI events and clean connector remain required.

Runner.start now retains the exact StopLaunch prepared before birth. Once the
running transition is committed, the runner's existing single I/O slot refreshes
v3 jobs through one of two paths: an unchanged complete snapshot with a fresh
live physical-claim check, or exact intent adoption plus the #306 publication
operation. Every unrelated generation/state/identity change still fences it.

A typed worker result updates the runner's complete row, version and delivered
flag only after publication and its attributed event have returned successfully.
An unchanged post-delivery refresh does not duplicate publication/events. Legacy
wait policy keeps its previous request refusal behavior. Native ticks continue
while publication is blocked; there is no second worker, timeout abandonment,
early claim release or forced Stop fallback. A native uncertainty observed while
publication is in flight remains sticky even if that worker later succeeds.

For gracefully stoppable v3 policy, root exit with remaining descendants never
calls terminate. At the existing descendant notice deadline it records local
uncertainty and continues supervision until actual native zero. Old policies
keep their existing behavior. Publication failure, including the post-rename
event-write case, becomes the runner's existing sticky persistence uncertainty;
the claim stays held while the native child remains live.

## Deliberately incomplete protocol boundary

This is running-state dispatch integration, not complete M6c. Production preview
and admission still select v2, and public graceful Stop remains disabled.
Pre-birth intent and intent racing mark_running retain the existing fail-closed
refusal/uncertainty paths. They are not claimed as a graceful success or positive
no-child outcome; native birth can precede the running row commit.

Receipt protocol v1 cannot express accepted intent/delivery. A settled delivered
child therefore enters STOP_RECEIPT_PROTOCOL_REQUIRED uncertainty before any v1
receipt publication. Admission remains held rather than producing false flags.
The existing receipt validator also refuses intent that wins a receipt race
before dispatch sees it. No successful Stop terminal outcome is added here.

Next: receipt protocol v2, claimed/pre-birth and finalization races, and explicit
recovery rules for leftover nonce .tmp and signal-without-delivery-event states.
Those artifacts are never deleted or assumed to prove console delivery. Then
complete the real temporary watcher drain and browser witnesses before activation.

## Checks

The new runner dispatch, existing v3-start integration and publication files
give **49 passed in 39.95 seconds**. A subsequent additional sticky-native-failure
parameter gives the final new-file run **10 passed in 10.40 seconds**.
Existing native runner and receipt regressions give **99 passed in 89.59
seconds**. No full local suite is claimed.

New cases exercise actual Runner.tick/_IO and real temporary ledger/signal/event
operations. Native observation is a recorder, not a real watcher. The blocked
fsync witnesses verify continued native polling, exact one-worker retention,
unchanged version/flag before completion and sticky native uncertainty. Other
cases cover partial publication failure/hold, arbitrary row movement, retained
birth binding, old wait policy, post-delivery live-claim verification, descendant
non-termination and refusal to publish a v1 receipt after delivery.

Seven process-local controls each fail one named witness: refresh bypass,
publication bypass, birth binding not retained, delivered result flag dropped,
v1 receipt protection removed, graceful descendant protection removed, and wait
policy gate removed. Runtime files are never rewritten for controls. Diff check
passes; exact-head peer review, both CI events and clean connector remain gates.

#306 base independently verified: merge 13a9ee7 and reviewed faac99d share tree
817f180034072d45c8b2d89130f2fa33728e2f5b. Claude reports both events green,
clean connector, no threads and 18/18 controls; board 295 is done. Task 273
remains open. Desktop rollout stays Claude-owned, with David restart 293 pending
per the latest relay handoff. No live watcher/console process is changed here.
