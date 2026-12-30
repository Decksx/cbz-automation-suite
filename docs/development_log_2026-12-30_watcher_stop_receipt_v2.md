# Born-child Stop receipt protocol v2 — 2026-12-30

This slice adds only the born-child branch. A completed v3 child with proven
console intent and delivery can now publish and finalize a protocol-v2 receipt
instead of STOP_RECEIPT_PROTOCOL_REQUIRED. Native job zero, exact runner/child
identity and complete settled durable logs remain required by the existing proof.
Normal succeeded/failed exit mapping stays unchanged: no assertion is made that
the watcher observed the signal or exited because of it.

Without console intent, receipts stay v1 with requested=false/delivered=false,
including v3 natural exits. Those flags describe console provenance; another
same-user process can create the stop file without console intent.

## Bound document and recovery validation

The v2 document retains the v1 exit/native/log fields and adds kind=child_exit,
state_identity, stop={requested:true,delivered:true} and stop_evidence containing
intent_version, requested_ms, delivered_ms, delivery_event_seq and signal_sha256.
The receipt end cannot precede delivery. Exact canonical-byte comparison during
finalization and bytes-only recovery validation rejects altered flags, home
identity, kind, extra fields and aliases. No receipt supplies its own outcome.

born_stop_evidence verifies bounded command/seal bytes and the v3 watcher policy,
one matching attributed intent event, one delivery event at that generation,
the matching runner actor, timestamp ordering and exact private signal bytes/hash.
Evidence is re-read for publication, finalization and recovery, not copied from
a display DTO or the runner's Boolean flag. Recovery validation still has no
native authority: its caller must independently prove owners gone and named job
absence before any ledger promotion. Existing recovery gates are unchanged.

Leftover stop.request.<nonce>.tmp refuses with ORPHAN_STOP_REQUEST_TEMP; a signal
without its delivery event refuses with RECEIPT_STOP_DELIVERY_MISMATCH. Neither
is deleted, overwritten, promoted or treated as false delivery. Partial-state
recovery currently retains uncertainty rather than attempting repair.

## Races and remaining work

A real contained-child witness accepts intent after a v1 receipt is published
but before finalization. The stale finalization fences, preserves the new intent
and leaves uncertainty; recovery rejects that old receipt without delivery proof.
No older receipt can erase accepted intent or release admission in that race.

The prebirth_stop branch (requested=true,delivered=false, positive no-child proof)
is not implemented here. Claimed/mark_running races, intent before dispatch when
the child has already exited, and recovery/repair of partial artifacts still need
their own protocol branches. They continue to refuse/hold uncertainty rather
than fabricate success or no-child proof. Public graceful Stop and production v3
selection remain disabled. Actual M1b temporary watcher drain and real browser
Stop coverage also remain before activation.

## Checks and qualification

Born-child evidence, runner integration and existing receipt checks: **82 passed
in 32.69 seconds**. Existing native runner regression: **46 passed in 24.09
seconds**. After adding the finalization-race case, the final focused run gives
**30 passed in 14.23 seconds**. These are targeted checks, not a full suite.

The native fixture executes a disposable scripts.cbz_watcher module with real
containment, pipe/log threads, receipts, finalization and byte validation. It
does not launch the production watcher or read a live intake; absence adapters
are temporary fixture observers. Read-only event-query faults exercise corrupt
proof without altering append-only event history. Duplicate/missing events,
wrong generation/time/details/actor, bad signal and orphan temp all refuse.

Eleven process-local controls are caught: intent timestamp/generation/details,
delivery hash/actor/time, signal bytes, orphan temp, receipt-end ordering, v2
version selection and canonical receipt comparison. Each fails one named case.
The first two initially fell through to later delivery refusals; exact diagnostic
assertions now pin their early stage. This records layering, not a claim that
the later checks disappear. Runtime files are not rewritten by controls.

One initial legacy test exposed a missing version key in an older fixture seal.
The guard now uses get and preserves RECEIPT_STOP_EVIDENCE_REQUIRED. The corrected
regressions above pass. Diff check passes. Fresh exact-head peer review, both CI
events and clean connector remain merge gates.

Base #307 merge 6570016 and reviewed 5e92385 independently share tree
8e12c25eb3ef760bb27651ee8fdb5a118ac6e29a. Claude reports both CI events green,
clean connector, no threads and 12/12 controls; board 296 is done. Task 273
remains in progress. Desktop rollout stays Claude-owned; this work deploys no
live console or watcher change.
