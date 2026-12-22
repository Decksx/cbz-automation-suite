# Runner ordering witnesses under slow storage — 2026-12-22 UTC

Comic #282 remains code-approved at 8c26010 but held after two failed push
attempts in run 51137857659. The PR event passed. A third unchanged retry or
fresh run is not authorized as a substitute for addressing the failed gates.

## Evidence and limits

Attempt 1, job 157925351860, failed the stalled-running-commit witness (#171).
Its diagnostic records LOG_DRAIN_OR_CLEANUP_TIMEOUT with fixture budgets
cleanup=0.3s/drain=1s, no pump error, and eventually complete logs with reader
and writer both exited. The native milestones record root_exit=790.671 and
terminate_at=zero_at=cleanup_at=790.984. This success assertion was exposed to
an unrelated tiny cleanup deadline while testing descendant supervision during
a blocked running commit. It does not establish a production cleanup defect.

Attempt 2, job 157941008692, failed the recovered-writer witness (#286) at its
15s until() watchdog before writer recovery. Local state was uncertain with
LOG_UNKNOWN_TAIL:OSError, and io.kind was hold. The test intentionally keeps
the append failing until it observes uncertainty persistence. The CI evidence
does not identify why that I/O took so long. Keep #286 open for recurrence;
this change addresses the fixture dependency and improves pending-worker
diagnostics, not an established underlying storage cause. Historical #171
reports outside this particular cleanup timeout also remain unproved.

## Change and checks

The stalled-commit witness now advances an injected runner clock only across
descendant grace and explicitly requires termination while mark_running is
still blocked. The clock then stays fixed while real cleanup/storage settles.
The recovered-writer witness uses local sticky uncertainty to release writer
recovery. Its new held-persistence parameter proves that even settled native
and log activity cannot close the claim while the hold worker remains pending.
After release, it still requires persisted uncertainty, incomplete durable EOF
and unknown_tail. These two witnesses use a bounded 60s real-I/O watchdog;
other until() callers retain 15s. Watchdog diagnostics add running/hold status
and I/O thread done/alive/age (age uses the runner's injected clock).

Final focused regression: **96 passed / 37.62s**, the runner and log files.
One new parameter case reconciles the runner count from 45 to 46. Six
process-local controls are caught: ignore advanced grace (1 failure), discard
fixture clock (1), disable sticky log EOF (2), remove cleanup timeout guard
(2), close claim before pending hold settles (1), restore the old persistence
wait (1). The last control deterministically stalls at the pending hold under
a shortened control-only watchdog. It reproduces the dependency, not the
unknown CI storage latency. Runtime files remain byte-identical to master.

No product deadline, persistence policy or uncertainty outcome changes. The
existing cleanup-timeout witnesses still fail when the production guard is
removed. All child processes are disposable fixtures inside inherited/native
Job Objects. No detached launch, real watcher, protected library or deployment.
Peer review, both exact-head CI events and clean connector remain required.
After this fix merges, refresh #282 from actual master and obtain fresh review
and both events on that changed head; do not relabel the two historical reds.
Desktop rollout remains held for board 260's Stop-shortcut confirmation fix.
