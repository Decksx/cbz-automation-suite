# Read-only runner claim observation — 2026-12-23

## Why this prerequisite comes before ownership composition

The existing runner retains a byte-range lock on byte zero of its private
locks/jobs/<job_id>.runner.lock file. No existing observation primitive reads
that evidence without acquiring a lock. RunnerClaimReader adds that primitive;
it is not wired into status, admission or process control.

The reader fences the immutable candidate generation before and after reading
the selected lock file. It checks path privacy, opens the existing file read-only
and unbuffered, and checks stream and current path identities for replacement or
modification. It never creates a missing lock file, enumerates history, constructs
a JobStore or acquires admission or runner locks.

Native ReadFile reads one byte through the fresh handle. Only error 33,
ERROR_LOCK_VIOLATION, yields held=True. Successful reads, including EOF on an
empty unlocked file, yield held=False. Other errors refuse and cannot prove
either outcome. Python's raw file read was measured first: a locked empty file
raises PermissionError with errno 13 and no winerror, which cannot distinguish
lock denial from access denial. Native ReadFile preserves the required code.

Microsoft documents that exclusive byte locks prevent other handles from reading
the locked region, including a second handle in the same process:
https://learn.microsoft.com/en-us/windows/win32/fileio/locking-and-unlocking-byte-ranges-in-files
https://devblogs.microsoft.com/oldnewthing/20140905-00/?p=63

The returned immutable ClaimEvidence contains file identity and a point-in-time
held flag. It does not identify the lock holder or prove a live runner. The next
composition must bind command/root evidence, exact native runner and child,
exact job membership and definite scan PID, then repeat generation/root fences.
It must also refresh claim evidence before publication; this snapshot is not a
capability or admission authority. A released or missing lock cannot release an
admission or prove watcher absence.

All I/O remains inside the caller's retained bounded observer worker. Cooperative
deadline checks do not cancel a blocked ACL or filesystem call; the worker slot
must remain retained until cleanup settles. This helper creates no worker.

## Verification

Claim, candidate, command and DAL tests passed: 152 in 12.51 seconds before the
final ordering-tripwire refinement; all 14 claim cases then passed in 0.98 seconds.
Fourteen claim cases include a real empty
file locked by msvcrt, observing it through another handle without taking or
releasing the lock, then observing release. File contents, size and mtime stay
unchanged. All files are temporary; no real watcher or production state is read.

Six process-local controls were caught: generation fences removed (2 failures),
file stability ignored (5), selected-path privacy ignored (1), arbitrary native
errors treated as lock evidence (3), lock violation ignored (1), deadline checks
removed (1). The deadline control is layered by the candidate reader: the test
fails on the diagnostic, since candidate_timeout still refuses the late read.
Controls never rewrite repository files. Full CI and exact-head peer/connector
review remain merge gates. No deployment before board task 260.

Progress: #291 merged as db9c53c88d443318ce3b9e765619c3e7940971b4. Its tree
c563995ed786880a039066f76bcef2672898482e independently matches d4efbd0.
Claude reports both CI events green, a clean connector, 144 local passes and
19/21 mutants caught. Board task 280 is done. Native/claim/scan composition
remains Codex's next unit; draft context PR 314 stays parked for batching.
