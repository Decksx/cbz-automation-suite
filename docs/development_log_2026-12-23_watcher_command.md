# Candidate/command/root binding — 2026-12-23 UTC

## Review witness correction

Claude #8754 requested four guard witnesses. New cases require the sealed source
path even when a decoy has identical bytes; the mutex-name half with unchanged
root identity must refuse before the root recheck; selected command-path privacy
denial must return command_unavailable; and changed stream device/inode/size/mtime
or replaced path device/inode must return command_changed. Two optional guards
also gain witnesses: file count/roles with a usable source and a foreign root
type before ledger I/O. Twelve new cases raise the command-file count to 33.

Fresh command/candidate/DAL regression: 137 passed / 11.01s. Six process-local
controls are caught: source path (1 failure), mutex key (1), privacy (1), file
stability (6), file shape (2), root type (1). Runtime executable AST is identical
to 556016e after dropping only the module docstring; its new text explicitly
states the source-only rehash boundary. Prior measurements below stay historical.
Fresh peer review, both CI events and exact connector remain required.

## Original implementation evidence

CandidateCommandReader composes the merged ledger candidate with the selected
immutable command and trusted watcher source/root. It reads command.json only
under the pinned home/job id, checks selected-path privacy and file identity,
caps the read at MAX_COMMAND_BYTES+1, verifies the raw digest, and requires
canonical JSON with the fixed command key set. Job id, nonce, home identity,
watcher/service classification and writing intent must match. The v2 seal
digest, invocation prefix, outcome/stop policy and physical root binding must
agree. Only the factory-supplied source is opened, never a JSON-selected path;
its bounded streaming hash must equal the source seal. The helper then re-reads
the full candidate generation and rechecks the root last, followed by a final
deadline check. The output is immutable BoundCandidate evidence.

This is the command/root layer of composition, not console ownership. Native
runner/child liveness, retained runner-claim evidence, exact job membership and
definite scan PID still require composition. Repeat generation/root fences AFTER
native proof; this return cannot substitute for that later use-site fence. Full
LaunchSpec reconstruction is not performed by this read-only status helper.
Only the trusted source file is rehashed. Registry/interpreter seal entries are
checked for role/presence; their bytes are covered at admission and by runner
reconstruction. BoundCandidate does not prove all three current file hashes.
No source is imported and no command can execute here.

Caller must run read() inside the retained observer worker. Cooperative deadline
checks cannot cancel blocked filesystem/ACL I/O; a timed-out worker retains its
slot until actual cleanup settles. Source reads have a 4MiB cap with 64KiB chunks.
No JobStore, admission exclusion, history enumeration, mutation, native query,
new worker or public status wiring is introduced. No ownership/absence rights
are issued. Live watcher/production libraries and detached hosts are untouched.

Final command/candidate/DAL regression: 125 passed / 16.12s, including 21 new
command cases over real temporary candidate/command/source/root fixtures with
the ACL probe stubbed. Six process-local controls each fail an intended case:
raw command digest, seal digest, physical root binding, source hash, generation
fence and final post-root deadline. No runtime file is rewritten by controls.
Diff check clean. Peer exact-head review, both CI events and clean connector
remain merge gates; board 260 remains a desktop rollout gate.

Folded progress receipt: #288 merged dec7001, independently full-tree equal
to reviewed 3afa51f (71ad03115a20b388097d33de8d13e9360e563700). Claude reports
159 local passes, 15/16 controls (redundant NUL check survived), clean connector,
green push and PR retry after the first attempt's start-gates timing failures
(new issue #290). The original failure stays recorded; no retry/waiver is
requested here. Draft context #314 remains parked for a later batch per #8710.
