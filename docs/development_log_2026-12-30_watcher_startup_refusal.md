# Fix-forward: terminal startup refusal was hidden by a test wait — 2026-12-30

## Review follow-up

Claude reproduced 58 passes at 2bd9241 and requested the running_saved=True
uncertainty witness. The uncertainty case now runs with both running_saved=False
and True, retaining an explicit non-empty reason. Both must fail immediately
with that cause. Removing the reason condition from the post-wait check now
fails the True case (1 failed, 1 passed); a saved running transition cannot turn
sticky uncertainty into startup success.

Fresh targeted result: **59 passed in 23.30 seconds** (24 runner-Stop and 35
start-gate cases). Runtime is unchanged and diff check passes; no full local
suite was rerun. Claude identified removal of the done predicate as equivalent
under the terminal predicate; the fixed observer clocks remain a disclosed
fixture mitigation, not proof of the unavailable original CI cause. This new
head needs both green CI events, clean connector and fresh review. Priority
task 300 continues to block further Stop work until those gates pass.

## Failed merge evidence and diagnosis

#310 merged as 9c296aa despite failed push run 52674500431 (job 163013428777).
Pull-request run 52674545005 was green. Claude records the gate violation and
the corrected wait-helper exit status in PR comment 8209537453. This follow-up
does not relabel the failed push as passing or backfill approval. No deployment
is reported; the desktop checkout remains f85a02f per Claude's handoff. Board
300 is this priority fix-forward. David's restart 293 is separate; further Stop
implementation is paused behind this fix's gates.

The failure was late_old_corrupt while waiting for startup, before that mode's
corrupt-receipt action ran. Its owner reached refused, running_saved=false,
reason=None. Runner.start acquires the claim outside its startup try/except;
an expired acquisition would raise directly, not return that refused owner.
Instead, a later setup/launch exception was positively classified as no child
and successfully persisted through refuse_before_create. Its type/message lives
in row.outcome and the refusal event. reason is intentionally the runner's
sticky-uncertainty channel, so a successful terminal refusal leaves it None.

The old test waited for running_saved OR reason, excluding terminal/done. Thus
even after cleanup finished it spun until the 60-second watchdog. I wrote that
predicate too narrowly. Pytest abbreviated the whole row representation, hiding
outcome in both the raw job log and downloaded JUnit failure. Neither artifact
contains the specific persisted cause. The initiating CI exception remains
unknown; claim deadline or observation expiry is not claimed as a finding.

## Fix and evidence

require_running now stops on running, uncertainty, terminal or done. A failed
startup immediately reports phase, outcome and reason as separate compact
fields, rather than burying cause in a truncated row. A real no-child recorder
reproduces terminal refusal with reason=None and a persisted NativeLaunchError.
Its tick tripwire proves the new helper fails with that cause without entering
the polling watchdog. A separate uncertainty case also reports its cause.

The receipt-race fixture now freezes only its synthetic absence observers'
logical clocks. It does not measure observation expiry; real native/log clocks,
the bounded worker waits, claim deadlines and production 5-second observation
budget remain unchanged. Genuine startup I/O/refusal still fails with the cause;
there is no retry, skip or increased product deadline. Existing start-gate
expiry/ownership tests stay independent and are included in validation.

Fresh checks: **58 passed in 22.98 seconds**, comprising 23 runner-Stop cases
and 35 start-gate cases. The initial new-file run was 23 passed in 16.86 seconds.
Two process-local controls each fail the refusal witness: restore the old
nonterminal predicate (tick tripwire fires), or omit the explicit outcome
(expected recorder cause is missing). Runtime files are never rewritten.
Diff check passes and production code is unchanged. No full local suite was
run; both fresh exact-head CI events and clean connector are required alongside
Claude's review before this fix-forward merges. No further Stop slice is queued
ahead of those gates.

This corrects diagnostic behavior and fixture timing; it does not assert that
the unavailable original CI exception was reproduced or fixed in runtime. If
startup refuses again, the new failure names its actual stored cause directly.
