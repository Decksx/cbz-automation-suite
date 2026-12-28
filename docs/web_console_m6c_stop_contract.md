# M6c: owned graceful watcher Stop

Proposed for independent review, 2026-12-28. This document enables no control.
Baseline: master 110fd15, M6b contract, watcher_graceful_stop.md (M1b), existing
job action routes, exact ownership reader, runner and receipt rules.

## Ownership and delivery order

Codex owns the contract, sealed stop derivation, durable intent, runner delivery
and receipt/recovery integration. Claude reviews the contract first, then owns
the Stop form and browser coverage against the accepted interface. Each slice
needs exact-commit review, both CI events, connector and pinned merge evidence.
Do not enable Stop in the schema, job views or page until its backend and a
real-browser/temporary-runner test are ready. Forced termination remains gated.

## Existing behavior to preserve

M1b accepts an absolute --stop-file path with an existing parent. An existing
entry means stop, contents are ignored, and observation latches the request.
It closes new directory admission, lets admitted units finish, drains callbacks
and observer threads, then releases the watcher mutex. Filesystem/poll errors
do not silently stop the watcher. There is no maximum graceful drain duration.

M6b seals omit --stop-file and use wait policy. A cached ownership DTO is display
only. JobActions.stop currently refuses admitted rows before claim; claimed or
running rows are NOT_STOPPABLE. Runner refresh currently treats stop_requested_ms
as uncertainty. Receipts currently assert requested=false and delivered=false.
All these seams must change together for new gracefully stoppable jobs.

## New seals and backward compatibility

Introduce v3 watcher seals with an exact typed watcher_stop binding:
{version: 1, policy: "job-stop-file-v1", relative_path: "stop.request"}.
Keep the existing physical watcher_start binding, watcher-exit-v1 outcome and
source/registry/interpreter file checks. The new stop policy is
watcher-graceful-v1. Maintenance v1 and watcher v2/wait remain supported and
retain their old behavior; a v2 watcher cannot gain Stop after it launches.
Changed schemas and policies require a fresh preview before admission.

The canonical setting argv continues to exclude --stop-file. For a v3 watcher,
trusted reconstruction validates the seal and its stop binding; trusted runner
code derives <pinned home>/jobs/<validated job_id>/stop.request and appends exactly
one --stop-file argument pair at birth. The sealed derivation policy, command's
home identity, job ID and nonce bind this augmentation. JSON/browser input cannot
choose its path or inject the argument. Preserve an auditable distinction between
setting argv and the derived launch argv; validation and reconstruction must
agree on the exact derivation before it can launch.

The runner checks the private job directory and home identity before birth.
An unexplained pre-existing request refuses that new launch rather than deleting
or reusing it. A real accepted pre-birth intent may refuse without a child.
Never unlink a request to make a second launch possible. Updating the ownership
command reader for v3 must preserve v2 support and the same generation/root/native
checks. No external watcher, matching path or PID can be adopted for Stop.

## Authenticated operator intent

Reuse POST /api/jobs/<job_id>/stop with exactly {nonce, state_version}. Keep Host,
session and CSRF gates, no query/body extras and the session-derived actor. Do
not add a PID/path-based watcher Stop endpoint. The page gets the action binding
from a fresh authenticated job detail response, never from the cached card alone.

Under the existing admission exclusion, validate the exact row, nonce, generation,
canonical command/seal and v3 graceful policy. Admitted rows keep the existing
before-tool refusal. Claimed/running v3 watchers may persist stop_requested_ms
and one attributed operator_stop_requested event, incrementing state_version.
Uncertain rows require recheck; old wait-only watchers and other writing tools
keep NOT_STOPPABLE. Terminal rows keep the existing fenced unchanged response.
Repeat requests must not append duplicate intent; stale bindings return STALE
and require refresh. Never clear a prior request.

Return the existing {job: ...} envelope with HTTP 200 after durable acceptance.
The public summary exposes stop_requested as a boolean derived from durable
intent, and stop capability from the verified policy. Acceptance is not delivery
or exit. A storage failure returns unavailable; no response may claim the job
did not stop or did not receive intent unless that is actually known.

No native/filesystem ownership scan runs under admission exclusion. The request
targets a sealed job intent; only its exact live runner claim may deliver it.
This avoids making GET ownership into a control capability or deleting a claim
because an observation is temporarily unavailable.

## Runner delivery and generation races

Only the runner holding the exact private byte lock and recorded identity may
publish the file. It rechecks home/job/claim/command bindings and durable intent,
then writes a private temporary file, flushes it and atomically renames it to the
derived request path. Bound and retain this I/O through the existing owned worker;
never block the runner's supervision loop or add an abandoned timeout thread.
Validate an existing final file and treat the same delivery idempotently. Record
delivery only after publication, tied to job/nonce/claim and current generation.
If publication succeeded but recording failed, retain uncertainty and recover
idempotently; do not claim that delivery failed or release admission.

Stop during claim, mark_running, refresh or receipt publication must not race
into a false no-birth or successful terminal state. The runner may adopt a newer
version only after verifying the same claim and the specific stop-intent
transition; arbitrary version/state changes still fence it. Check intent before
birth and handle intent arriving immediately after that check through graceful
delivery. A born child is always supervised. Receipt/finalize races require
fresh row binding; they cannot overwrite or erase accepted intent.

Publication proves delivery of the cooperation signal, not that the watcher has
observed it. Continue supervising indefinitely while units drain. Native denial,
log loss or a delivery timeout follows existing hold/uncertainty behavior and
never escalates to terminate. Closing the console does not cancel the runner.

## Receipts, recovery and honest UI

Extend the receipt protocol explicitly for graceful policy and validate it in
publication, finalization and recovery. requested reflects accepted durable
intent; delivered reflects validated publication by the matching runner. A file's
presence after restart alone cannot identify its writer or prove delivery.
Keep command/seal identity, exact runner/child, native job zero and settled,
complete durable logs as terminal requirements. Never finalize on file presence,
root exit alone, a request timestamp or an elapsed grace period.

Retain normal succeeded/failed outcome mapping in this slice. Do not assert a
distinct "stopped" outcome solely from request plus zero exit: the watcher may
have finished naturally before observing the file. Show "Stop requested" while
still running and "Finished after a stop request" when supported by the receipt.
State clearly that active work finishes and stopping can take an unbounded time.
No force button, automatic fallback, restart or stop-and-start is introduced.

## Required evidence and next slices

1. Typed v3 seal/derivation and old-version refusal/compatibility, including a
   browser-supplied path/argv tripwire and exact private derived launch argv.
2. Durable fenced intent with repeated/stale requests, wrong job/nonce, private
   path replacement and all claim/birth/version races using explicit events.
3. Retained runner publication and retry, partial publication/record failure,
   log/native failure and no forced termination. Use disposable contained jobs.
4. Actual M1b temporary watcher fixture drains an admitted directory while holding
   its mutex. Pending arrivals stay for the next session; no production intake.
5. Receipt/recovery truth under crash and natural-exit races; no request or file
   alone releases admission. Existing maintenance and v2 behavior stays pinned.
6. Real-browser job Stop with real security, route, durable intent and temporary
   runner signal. Mutants must catch a missing policy gate, lost fence, false
   delivered flag, premature terminal state and missing UI action binding.

M6b is complete in source: #295 merged 110fd151c55bb7f3b056209db8e766de35c867d3;
its tree 1f96233d5ecb2f37316a6d769a66d07b763b7eb9 equals cf8e366. Claude reports
green exact-head CI after one #296 recovery-flake retry, clean connector and
5/5 mutants caught. Board 251 can close; 273 tracks this next contract. Desktop
rollout remains blocked on 260 and David's existing task 285 in David's Work.
