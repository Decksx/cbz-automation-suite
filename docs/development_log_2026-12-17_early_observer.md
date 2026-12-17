# Runner owns watcher observation before reconstruction — 2026-12-17 UTC

Production factory inspection exposed an ordering gap: Runner.start attached
the watcher observer only after both reconstructions. Since reconstruction now
uses the bounded worker, its timeout can return while cleanup remains live.
The pre-birth refusal path then had no observer to keep the runner claim held.

For a ledger-validated watcher command, Runner.start now requires and attaches
the provided observer before the FIRST reconstruction. The trusted registry
must use that same runner-owned observer. Existing tick cleanup gating therefore
also covers first/second reconstruction failure, not just pre-birth observation.
Missing observer refuses before parser execution. Native birth, proof consumption
and state-transition policies are otherwise unchanged; no factory/route activation.

80 focused tests passed/44.51s across watcher gates and runner lifecycle. Three
new cases cover each reconstruction pass and missing authority. A frozen clock
advances only after the worker signals entry, avoiding a wall-clock scheduling
assumption. While its event holds cleanup, ticks cannot release the claim or
dispatch release I/O. Release and actual worker exit permit eventual claim close.
Process-local controls and final focused checks are recorded on the PR.
Tests use temporary private ledgers and native-birth recorders, never a watcher.

This is a prerequisite discovered while preparing production verifier selection.
Server/runner factory binding, HTTP Start and exact ownership projection remain
next; Preview form stays Claude-owned. No protected data, detached launch,
deployment or full local suite. No parallel change to tool_routes._summary.
