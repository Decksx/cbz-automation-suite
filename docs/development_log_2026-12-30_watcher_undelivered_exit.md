# Born child exits before Stop dispatch — 2026-12-30

## Review follow-up

Claude's review at 7daf3a1 caught 16/19 controls. New intent-query fault cases
return missing, wrong-time or wrong-details evidence while delegating all other
connection operations, including writes. Each requires
STOP_UNDELIVERED_INTENT_REQUIRED and confirms no operator_stop_not_delivered
event was written. Bypassing the intent guard fails all three cases; a later
receipt refusal cannot mask that early evidence-write boundary.

A privacy witness passes the entry/adoption checks, then refuses the selected
job check only after native proof completes. It requires that refusal and no
new outcome event. Removing the recheck fails one case. Patches are restored
before claim cleanup. Native proof is explicitly isolated in these guard tests;
the real contained-child proof remains covered separately.

The no-delivery timing witness records intent at 1000, outcome at 1100 and tries
to construct a receipt ending at 1050. It requires EXIT_RECEIPT_PREDATES_STOP:
ending after intent alone is insufficient. Replacing the outcome-time check
with request time fails one case. No receipt file is created by this constructor
test. These controls never rewrite runtime files.

Fresh focused run: **55 passed in 25.31 seconds**. Runtime bytes are identical
to 7daf3a1 and diff check passes; no full local suite was rerun. The earlier
46 native/53 legacy receipt results remain attributed to that unchanged runtime.
Fresh exact-head review, both CI events and clean connector remain required.

This slice implements the requested=true/delivered=false child_exit branch when
the same retained runner positively knows no publication was attempted and the
born child and durable logs have finished. It does not infer that outcome from
missing files/events, an empty child column, or a newly attached process.

Runner tracks stop_attempted before it calls delivery and never resets that live
history after failure. Its existing owned I/O slot performs terminal preparation:
if intent arrived after the last running snapshot, it adopts only that exact
transition, rechecks the live physical claim, and obtains fresh native-zero and
complete log proof. Both pre/post-proof row fences remain. It rejects existing
signal/temp artifacts and conflicting outcome events before appending one
operator_stop_not_delivered event with outcome=child_exited_before_dispatch.
This records evidence, not a terminal state, and does not release admission.

Receipt publication uses the adopted version. Only after publication succeeds
does a typed worker result advance the runner's row/version; finalization then
repeats the full proof through the existing live-claim path. Normal v1 and proven
delivery=true paths retain their behavior. A failure stays sticky uncertainty.

## Receipt and recovery meaning

The receipt is protocol v2, kind=child_exit, requested=true, delivered=false.
Child identity and native exit code are non-null and the normal succeeded/failed
mapping is retained. stop_evidence retains intent version/time; delivered_ms,
delivery_event_seq and signal_sha256 are null. It also binds the exact
no_delivery_event_seq, no_delivery_recorded_ms and publication_outcome. The
receipt end cannot precede that recorded outcome. The completed UI label remains
"Finished after a stop request"; no observation/causality assertion is added.

Bytes-only recovery validation requires the same matching runner actor, event
shape/time/generation and outcome exclusivity. An event for both delivered and
not-delivered, duplicates, changed signal presence or an orphan nonce temp refuse.
The recovery caller still needs independent fresh native owner/job absence
proof; a receipt is not permission to import by itself. There is no artifact
deletion, repair or promotion by presence/absence here.

Only the never-attempted case is implemented. Attempted delivery, including any
unknown or partially failed stage, cannot be reclassified as delivered=false.
Intent accepted after an older receipt was already published still fences
finalization and holds uncertain. Pre-birth positive-no-child, mark_running
races, known pre-publication failure outcomes and partial-artifact repair remain
separate next work. Public graceful Stop and production v3 selection stay off.

## Evidence

Final focused checks: **50 passed in 24.33 seconds** across no-dispatch guards,
runner Stop and Stop receipt proof. Existing native runner checks: **46 passed
in 26.42 seconds**. Legacy receipt regression: **53 passed in 21.01 seconds**.
No full local suite is claimed. An earlier related run was 87
passes before the last focused guard additions; it is not relabeled as final.

The real contained temporary-module case now completes a v2 false-delivery
receipt when natural exit/log settlement wins before dispatch, then validates
the same receipt through the recovery byte path. Flags/home/kind tampering is
rejected. The delivered, no-intent and late-finalization-race cases remain.
Unit guard cases explicitly isolate native proof; the actual native cases never
stub it. No production watcher, intake or desktop console process is touched.

Fifteen process-local controls are caught: no-attempt type/value guard (3
failures), native/log proof (1), initial/final row fences (1 each), unexplained
artifact check (2), outcome event (1), runner attempt memory (1), dispatch (1),
version adoption (1), proof actor/time/details/count/conflicting-delivery checks
(1 each) and later signal-artifact proof (1). Controls never rewrite runtime
files. Diff check passes; exact-head peer review, both CI events and clean
connector remain required before pinned merge.

Base #308 merge 51fadd1 and reviewed edb8c01 independently share tree
a56789a667390687e95c98a3b803ee1fd39252f3. Claude reports green push, one PR
rerun after #280's session.json flake, clean connector and no threads. Board 297
is done; task 273 remains in progress. Desktop deployment remains Claude-owned,
with David restart 293 pending per the latest handoff. This source work deploys
no live change.
