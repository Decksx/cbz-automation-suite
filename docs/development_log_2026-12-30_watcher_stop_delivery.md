# Owned-worker Stop publication operation — 2026-12-30

## Publication-boundary review follow-up

Claude's review of cd0929f caught 11/17 controls. All six survivors now have
witnesses. The adoption wrapper moves the row after its home lock is released,
and delivery must refuse before either temporary or final signal creation. The
initial identity witness now also requires no temporary file. A simulated
directory change after fsync must refuse before rename; a later refusal is too
late. A rename wrapper corrupts the final bytes before readback and must prevent
the delivery event. A deliberately wrong-hash event is inserted at creation
(append-only history is never edited); repeat must reject it with unchanged
signal bytes. A claimed row with a positive child also pins the state check
independently of the child-PID check. That is a defensive inconsistent-row case,
not a claim that normal mark_running commits half its transition.

Removing each of those six checks gives one failing witness. A seventh control
removes the OSError mapping and gives two failures. Publication now maps OSError,
including a pre-existing exclusive temporary path and event-write OSError after
rename, to STOP_DELIVERY_UNAVAILABLE. The public wrapper documents that this
code says nothing about whether publication already happened. It is not a
safe-to-retry or definitely-not-delivered result. Existing temporary/final files
are preserved, with no deletion, overwrite, repair or false delivery event.

Fresh delivery/adoption/intent checks: **71 passed in 25.27 seconds**, including
21 publication cases. Diff check passes; no full local suite. This follow-up
changes only error classification in runtime; signal/adoption ordering remains
as reviewed. Fresh exact-head peer review, both CI events and clean connector
are required. Runner dispatch, receipt protocol v2 and partial-state recovery
remain pending; the helper is still unwired.

This unit supplies the publication operation for subsequent runner integration.
It remains unwired: runner transition races and receipt protocol v2 must be
handled before public Stop or production v3 selection. It is not a claim that
runner integration, graceful watcher drain or the end-to-end Stop flow is done.

deliver_stop_intent composes exact-claim adoption with the retained birth-time
StopLaunch binding. It requires a running row with a positive child identity,
the same physical private job directory and fixed stop.request path, and exactly
one matching operator_stop_requested event at the adopted generation/time.
This implements the event-binding follow-up raised in #305 for publication.
The complete row is rechecked under admission exclusion before any signal I/O.

The operation exclusively creates a private temporary file, writes a canonical
job/nonce/runner/command-bound signal and flushes/fsyncs before a Windows atomic
non-replacing rename. It rechecks directory/privacy and signal bytes, then
records operator_stop_delivered with the signal hash under a final live-claim
and complete-row fence. It does not change the row generation or release the
claim/admission. A repeated call returns unchanged only with both the matching
committed delivery event and matching private file. An external file is never
overwritten, deleted, or used as proof of console publication.

Call this function only through the runner's retained I/O slot, never its native
polling loop or a throwaway timeout thread. The test uses the actual _IO slot
and a held fsync to prove the operation remains unsettled with its claim open.
The caller must retain the slot and claim until actual completion even after a
notice deadline. This unit does not yet add the production dispatch call.

## Partial failure boundary

If rename succeeds but event persistence fails, the signal may already have been
observed. The helper raises, leaves the claim/admission held, and records no
successful delivery. A fresh call refuses the now-unattributed file rather than
inferring its author. Temporary files left by earlier failures are also not
removed to make a retry succeed. Runner wiring must turn such failures into its
existing retained uncertainty path. Recovery for these partial states, and
receipt requested/delivered provenance, are still required. This is deliberately
not automatic repair or a complete idempotent recovery implementation.

Next: integrate adoption/publication into claimed/running runner transitions,
then receipt protocol v2, native/log settlement and pre-birth race proof. A
claimed row is never positive no-child proof, and the current receipt path
correctly refuses accepted Stop intent. Public activation must wait.

## Checks

Initial related run: **62 passed in 24.06 seconds**, across publication, adoption
and intent. After two additional running-child refusal cases, the final
publication-file run gives **14 passed in 6.15 seconds**. All fixtures use
private temporary state, not a real watcher or desktop process.

Seven process-local controls caught: missing intent event check (1 failure),
changed bound path accepted (1), changed directory identity accepted (1), fsync
omitted (1), final row fence omitted (1), claimed intent allowed to publish (1),
and delivery event omitted (1). Source files are not rewritten by controls.
Diff check and fresh exact-head peer review, both CI events and clean connector
remain required; no full local suite is claimed.

#305 base independently verified: merge 6765995 and reviewed fcda838 have the
same tree 2b02ecb43d4175dd8d7ac0b0ea3f764906526a72. Claude reports both CI
events green, clean connector, no threads and 15/15 controls caught; board 294
is done. Task 273 remains in progress. The desktop checkout remains f85a02f;
restart task 293 and Claude's runtime rollout receipt 272 remain pending as of
the handoff. This operation is not deployed by its source PR.
