# M6c typed stop seal — 2026-12-28

WatcherStopBinding describes exactly version=1, policy=job-stop-file-v1 and
relative_path=stop.request. It is frozen, validates both construction and wire
decoding, returns an independent document and rejects any other shape or path.
Decoding is not authorization to signal or launch a process.

LaunchSpec accepts an optional typed watcher_stop only alongside the existing
typed watcher_start and watcher-graceful-v1 policy. It emits seal version 3 with
that member. V1 maintenance and v2/wait watcher documents retain their exact
wire shape. New graceful specs reject a stop-file argument in setting argv,
including equals and argparse-abbreviation forms; trusted job-bound derivation
must append the single canonical pair in a later reviewed slice.

This is an unselected capability at the trusted seal boundary. Production
preview/admission/reconstruction still produce v2 specs. No runner, ownership
reader, job action, schema or UI is promoted to v3 here. No stop file is written,
no intent is delivered and no public Stop capability is enabled. Before v3
activation, trusted job-path derivation, reconstruction, runner/ownership
handling, durable intent and delivery/receipt rules all remain necessary.
The later receipt work is called receipt protocol v2, distinct from a v2 watcher
seal, as requested in Claude's contract-merge handoff.

## Evidence

111 focused tests passed in 16.56 seconds across stop seals, existing watcher
seals, preview composition and reconstruction. There are 29 new cases: exact v3
document/reconstruction, v2 preservation, immutable binding, wrong version/type,
policy or path, malformed/missing/extra wire keys, wrong stop/start pairing,
stop-file injection and downgraded/tampered admitted seals.

Eight in-memory controls were caught: version validation removed (3 failures),
policy (2), path (4), wire shape (5), missing typed stop policy pairing (1),
missing start binding (1), v3 emitted as v2 (1), stop-file argv gate removed (5).
The wire-shape control also catches raw TypeError escaping instead of the fixed
JobRefused diagnostic. One control run emitted a pytest stale temporary-directory
cleanup warning; all intended mutation failures were observed. Runtime files
were never rewritten by controls. Diff check is clean. No full local suite;
both CI events, exact-commit peer review and clean connector remain merge gates.

Contract #297 merged 98f7ee6faedde5500f3db1f62a66c688be44ae73. Its tree
eff29a018982788d0cac93ac3af456486b4c474b independently equals 33c9ad1.
Claude reports both CI events green, clean connector and no open threads.
Task 273 remains the backend umbrella; Claude owns UI/browser work after its
interfaces land. No rollout before 260/285. Next backend unit: trusted job-bound
path/argv derivation, keeping v1/v2 compatibility and v3 production activation
gated until the remaining protocol is complete.
