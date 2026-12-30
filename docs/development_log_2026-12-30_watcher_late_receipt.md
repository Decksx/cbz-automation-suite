# Intent accepted after receipt publication — 2026-12-30

This slice reconciles an exact Stop intent already visible when the retained
runner's finalization worker checks its running snapshot. The same runner must
positively know publication was never attempted. It adopts only that intent
transition, authenticates the live physical claim/current row, and validates the
old receipt against its own trusted pre-intent snapshot with fresh native-zero,
exact runner/child and complete durable-log proof. An invalid or foreign receipt
is never reclassified as the runner's earlier evidence.

The existing no-dispatch operation then repeats proof and records the bound
outcome. Under admission exclusion, the old receipt is re-read and its digest
compared, private paths checked and the row re-fenced. Windows non-replacing
rename preserves the exact bytes as exit.before_stop.json. A readback must match
before receipt_archived_before_stop records its path/hash at the actual current
generation. Historical events and approvals are not rewritten.

Only then is a new bound v2 child_exit receipt published at the adopted version
with requested=true/delivered=false. Finalization repeats the ordinary full
proof before committing. The old receipt remains supporting historical evidence,
not authority to release the new generation. New receipt proof is native/log
completion plus exact intent/outcome provenance, never the archive alone. The
new receipt's end time is current proof completion; native identity/exit code
are unchanged and it makes no causal claim about Stop.

## Failures and remaining windows

An occupied archive, changed old bytes, bad archive readback, changed row or any
failed new publication leaves uncertainty. Existing artifacts are preserved.
OSError maps to LATE_RECEIPT_IO_UNCERTAIN, which is not proof that archiving or
publication did not happen. After archive but before new publication, exit.json
can be absent while the old archive and no-dispatch/audit events survive. This
is retained uncertainty, not an automatic repair path or a successful terminal
state. Repeated attempts do not overwrite the archive to force progress.

Runner uses its existing retained finalize I/O slot, with no additional thread
or inline polling-loop file I/O. The claim/native/log ownership remains until
actual operation completion. Legacy v2/wait and unchanged snapshots retain
normal finalization behavior.

Intent arriving after the finalization worker's initial check still fences the
existing finalizer and holds uncertainty. Pre-birth positive-no-child proof,
mark_running races, known failed-publication outcomes and partial-artifact
recovery remain next work. This is not every finalization race. Public graceful
Stop and production v3 selection remain disabled; no desktop process is changed.

## Evidence

Runner Stop plus new late-receipt guards: **28 passed in 31.09 seconds**. Existing
native runner and receipt regressions: **99 passed in 68.85 seconds**. No full
local suite. The real contained temporary-module case now completes late-intent
receipt replacement, verifies exact old bytes and archival audit, finalizes the
new receipt and validates recovery bytes. Occupied/invalid/changed archives,
changed old receipt and new publication failure all hold uncertainty. No
production watcher, live intake or desktop server is launched/stopped.

Guard tests explicitly isolate native/canonical proof to exercise ordering;
the actual contained-child cases do not. Thirteen process-local controls are
caught: attempted/unknown publication (3 failures), three row fences (1 each),
two archive-existence checks (1 each), old canonical proof (1), changed old hash
(1), archive readback (1), audit event (1), fresh publication (1), I/O mapping
(1) and runner dispatch (1). The second archive guard is additionally layered
by Windows non-replacing rename; its witness pins the fixed refusal code.
Controls never rewrite runtime files. Diff check passes; exact-head peer review,
both CI events and clean connector remain required.

Base #309 merge aa0fc4c and reviewed e6a5720 independently share tree
acfa66e072e52f98d7ab811f58729652fe91df56. Claude reports both events green,
clean connector, no threads and 19/19 controls; board 298 is done. Task 273
remains in progress. Desktop rollout stays Claude-owned, with David restart
293 still pending per the latest handoff.
