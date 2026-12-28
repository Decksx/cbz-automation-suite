# V3 ownership command recognition — 2026-12-28

CandidateCommandReader now recognizes v2/wait and v3/watcher-graceful-v1 seals
with the existing canonical watcher invocation and outcome. V3 requires the
exact WatcherStopBinding document. A v2 seal cannot carry that v3 member.
V3 setting argv must contain only strings without NULs and cannot supply a
stop-file option, including equals or abbreviated forms. The reader derives
or opens no stop-file path and grants no Stop capability.

The raw command and seal digests, command generation/classification, trusted
source hash, physical root/mutex binding and final generation/root/deadline
checks remain in the common path. Return type and public DTO shape are unchanged.
Only source bytes are rehashed here; registry/interpreter byte verification is
still the admission/runner responsibility. Native identity, claim and membership
proof remain separate prerequisites in OwnershipReader.

## Evidence

115 tests passed in 10.27 seconds across v3 commands, existing commands,
ownership and owned-status projection. After preserving the original fixture
generation checker explicitly between witness phases, the 27 new v3 cases
passed again in 8.85 seconds. They cover a real temporary canonical v3 command,
version/policy/mapper mismatches, modified/missing/malformed stop bindings,
v2-member downgrade, stop-file argv injection, source/generation requirements
and composition through the real OwnershipReader with fixed native evidence.

Five in-memory controls caught: stop binding check removed (10 failures),
version/stop-policy pairing (2), v2 member exclusion (1), v3 argv gate (7),
source hash (1). Runtime files were not rewritten by controls. Diff check passed.
No full local suite. Fresh exact-commit peer review, both CI events, clean
connector and pinned merge remain required.

Production preview/admission still produce v2. This closes the status-reader
compatibility prerequisite before future v3 activation; it does not wire
registry or runner derivation, durable intent, publication, receipts or UI.
Next backend integration must select only a complete supported protocol, keep
old v2 behavior and retain claim/fresh-absence/deadline fences. No rollout before
260/285. Receipt protocol v2 remains distinct from watcher seal version 2.

#299 merge independently verified: e329797421ac1a76f8479b9ed7f0d3d4d3d5ed46,
tree 3f07b9c7f4de5b9d81a9a37269c94f25f65968f8 equals 93d84d7. Claude reports
green exact-head CI, clean connector and 17/17 controls caught. Board 289 is done;
273 remains the backend umbrella. No standalone context PR is opened.
