# Log retry fixture and observer guard — 2026-12-16

Issue #267 records three publication-recovery tests that failed pump.join(5)
under CI load with all bytes durable. The exact cause of the scheduling/storage
delay is unproven. These tests assert retry and sticky EOF semantics, not a
five-second performance guarantee. Their finite one-chunk BytesIO input fits
the queue, so the tests now drive the real reader and writer loops in order.
They retain real temporary disk writes, fsync, replacement refusals, retry
counts, exact bytes, durable offsets, error classification and sticky EOF checks.
No product timeout, retry policy or runtime byte changes.

A separate threaded witness holds final publication behind an event after all
bytes become durable, then joins with zero budget. It requires unsettled AND
incomplete, with cancellation requested, despite equal read/durable offsets.
Its bounded 30-second waits are harness coordination/cleanup only. This pins
why the old CI result is not itself a false durability or completion report.

The #266 review's missing observer-type witness is also added: a foreign object
must refuse before the private composition builder is entered. Removing that
public check trips the private-builder assertion. No guard is moved or added.

Focused validation: 90 passed / 24.35s across index retry, logs and registry construction.
Four process-local controls cover sticky policy, bounded replacement recovery,
false settlement, and the observer type check. Normal checks and exact control
counts: 3 sticky, 15 replacement recovery, 1 false settlement and 1 observer
failure. Runtime modules are changed only in each
control process's memory, never on disk. No live watcher, protected data, native
detached launch, deployment or full local suite. CI remains the full-suite gate.

Next backend work remains reconstruction, bounded serialization, HTTP/factories
and exact ownership; watcher Start remains disabled. Issue #257 remains open
for recurrence evidence. The original #267 CI delay is not reclassified as a
measured root cause by changing these test fixtures.
