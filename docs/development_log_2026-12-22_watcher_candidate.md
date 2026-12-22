# Ownership candidate ledger reader — 2026-12-22 UTC

CandidateReader supplies immutable ledger hints for the later exact-owner
projection. It opens the pinned home's existing database read-only through
DAL, validates the ledger home pin, and reads at most two holding watcher
rows in one read transaction. Returned text is bounded with substr; seal,
progress and command JSON are not fetched. Multiple candidates, malformed
service classification, missing native identities or foreign job names refuse
instead of implying no owner. Home/privacy and database identity are checked
before and after; unchanged() re-reads the complete generation/identity tuple.

There is no JobStore construction, admission exclusion, native process query,
directory listing, mutation or production wiring. The connection has a 50ms
busy timeout and a cancellation/deadline progress handler. Cooperative checks
discard late results. Filesystem/ACL operations can still block: callers MUST
run this seam in the existing retained observation worker, not the HTTP thread,
and retain its slot until cleanup settles. This is not a new thread wrapper.

These are candidates, never ownership or absence authority. Command bytes,
seal/root bindings, native PID/FILETIME/session and exact job membership must
still be verified. Re-read generation after native proof and recheck root last
before displaying console ownership. Claimed/admitted rows without a child
identity refuse; no PID, wrapper or external watcher is adopted. Integration
with the observer, server factory and 12-key DTO remains a subsequent unit.

Focused candidate + DAL regression: 83 passed / 7.14s. Six process-local
controls caught: ledger pin removed (1 failure), ambiguity ignored (1), final
database identity check removed (1), deadline ignored (1), generation comparison
bypassed (10), native job-name check removed (1). Runtime bytes are not rewritten
by the controls. Tests use temporary WAL ledgers and stub the ACL probe; explicit
privacy refusals, read-only/closed connections, missing database, no admission
or history calls, overlong fields, partial identities and cancelled/late results
are covered. No native process, watcher, detached host or production data.

This slice does not change admission, status classification, UI launchability
or the desktop deployment. Peer review, both source CI events and exact clean
connector remain merge gates. Next: bounded command/seal/root binding and exact
native membership, then read-only observer composition and catalogue integration.
