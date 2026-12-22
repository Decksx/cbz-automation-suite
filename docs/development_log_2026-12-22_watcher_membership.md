# Exact native watcher membership observation — 2026-12-22 UTC

observe_membership(job_id, expected_child) is a read-only point observation.
It requires the expected child's same session as the caller, opens that PID
with query-limited/synchronize rights, compares its full native identity and
requires it alive. It then opens the derived named job with JOB_OBJECT_QUERY
only and calls IsProcessInJob against that non-null job handle. Only a true
membership result followed by another identity/liveness check yields member.
Not-member, gone and unknown remain distinct; denied/missing/failed evidence
never yields member. Both query handles are closed on every outcome, including
when closing the other handle fails. Nothing acquires process-control rights,
adopts a process, creates a job or calls a termination primitive.

The API contract was checked against Microsoft's
[IsProcessInJob documentation](https://learn.microsoft.com/en-us/windows/win32/api/jobapi/nf-jobapi-isprocessinjob):
the process handle needs query access and the explicit job handle needs query
access; NULL would test membership in any job, so it is forbidden here.

This adapter is UNWIRED. Run it in the retained bounded observation worker;
it supplies no independent deadline wrapper. Ledger nonce/generation,
command/seal/root binding, definite scan PID and final generation/root rechecks
are still needed before projecting console ownership. A point proof can expire
immediately; it is never admission authority or a control handle. Candidate
reader #288 and this native seam are independent prerequisites, not integration.

Final focused regression: 134 passed / 30.88s across membership, existing Win32
and recovery files. Nineteen new cases include a real two-job contained fixture
that proves own-child membership, rejects the foreign child and current parent,
rejects reused creation evidence and leaves both children alive after query
handles close. Failure doubles cover wrong session/PID/creation, denied/missing
handles, failed membership query, exit during proof and handle-close failures.
All fixtures stay inside inherited/native Job Objects; no detached host, real
watcher or protected production data is used.

Six process-local controls caught: session bypass (1 failure), identity checks
removed (4), false membership ignored (1), null job allowed (2), final liveness
ignored (2), job-handle close removed (8). Repository runtime bytes remain
untouched by the controls. Diff check clean. Peer exact-head review, both CI
events and clean connector remain merge gates. Status, admission, catalogue
and desktop deployment are unchanged; board 260 remains a rollout gate.

Progress record for the implementation handoff (no new standalone context PR):
swarm #313 merged cabba59, independently tree-equal to reviewed a1f69c8
(0af2c41180169293ef31d70b1cfdb983b319f97a). Existing context draft #314 is
parked for a later batch. Codex next binds ledger candidate, command/root and
native proof into the retained observer slot, with generation/root rechecks.
