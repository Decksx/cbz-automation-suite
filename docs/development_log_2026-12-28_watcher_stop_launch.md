# Job-bound watcher stop launch preparation — 2026-12-28

prepare_stop_launch validates a trusted v3 spec and immutable command against
separate pinned home/identity and expected live-claim job ID/nonce inputs. It
derives only <home>/jobs/<job_id>/stop.request and appends exactly one canonical
--stop-file pair to the setting argv. No command field can select a path or argv.
The returned StopLaunch is immutable, and the admitted seal is not modified.

Before filesystem work, require the exact command envelope, job/nonce/home
binding and strictly integer identities. Then require existing plain directories
for home/jobs/job, matching pinned home identity, selected-path privacy and no
existing request entry. Symlink/reparse/non-directory metadata refuses. Rehash
the source/interpreter/registry via LaunchSpec.validate, then repeat privacy,
directory identity and request-absence checks. No directory/file is created,
deleted or reused. Storage/ACL errors refuse with a fixed diagnostic.

This helper is unwired and is not launch or control authority. The caller must
read the command through its retained live claim and run this blocking work in
a retained I/O worker. It must still fence the claim, honor pre-birth intent and
consume fresh absence before attempting birth. The checks leave a filesystem
check-to-use window; they do not create a malicious-same-user security boundary.
Production still produces v2. CandidateCommandReader still accepts only v2;
its v3 compatibility and runner/registry integration must land before activation.
No Stop request, receipt or UI capability is enabled by this PR.

## Verification

133 tests passed in 19.25 seconds across the new helper, stop seals, existing
watcher seals, preview composition and reconstruction. There are 22 new cases,
covering exact argv/no writes, claim/home changes before I/O, invalid trusted
inputs, missing parents, existing requests, privacy denial, directory replacement
or new request during hashing, reparse metadata, old wait policy and tampered seal.

Nine in-memory controls were caught: nonce binding (1 failure), boolean identity
type check (1), pinned home check (1), privacy (1), request absence (3), directory
stability (1), seal validation (1), argv augmentation (1), directory metadata (3).
One control run emitted pytest's stale temporary-directory cleanup warning.
Controls did not rewrite runtime files. Diff check is clean. No full local suite.

The initial worktree creation raced with creation of the prepared file directory
and refused; the first test invocation collected no tests. The prepared files
were copied into a subsequently completed, verified worktree before the passing
checks above. No tracked files were lost or overwritten by that setup failure.

Merge #298 independently verified: 5d13ac494fd138963645560838fa3e0feae28d71,
tree 900ebe98c93dbc133dd060d3248a8c4c6f470967 equals a083e2a. Claude reports
green exact-head CI, clean connector and 12/12 controls caught. Task 273 stays
open. Fresh peer review, both CI events, connector and pinned merge remain gates.
No rollout before 260/285; receipt protocol v2 remains later work.
