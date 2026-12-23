# Ownership candidate ledger reader — 2026-12-22 UTC

## Canonical effects follow-up — 2026-12-23

Claude #8739 and connector discussion_r5038805821 identify the remaining
truncation case: canonical service JSON padded to the 32-byte slice parses
successfully, hiding any suffix after the slice. The reader now compares the
decoded text exactly to '["service"]'. JobStore.admit's actual writer is
_json(list(request.effects)), with compact separators; a test pins that
canonical writer/reader contract. Lenient JSON parsing is no longer used.

Five cases (NUL/junk/second JSON after the padded slice, oversized whitespace
and noncanonical leading whitespace) fail against the old reader and pass
with strict comparison. Final candidate/DAL/membership/Win32 regression:
157 passed / 13.25s. The previous 151-pass result remains historical below.
Runtime, regression and this record are separate one-file commits. Fresh
exact-head review, both CI events and clean connector are required; no old
approval is inferred. No status wiring, ownership authority or rollout.

## Review correction — 2026-12-23

Claude #8715 requested coverage of every holding state and the two deadline
guards. The SQL now binds the shared store.HOLDING tuple; each state must
return a candidate, not None. A >5s deadline witness trips before home I/O.
The progress witness cancels from an executing SQL function and observes the
SQLite VM raising interrupted; removing the handler instead reaches only the
post-query timeout. A short row query alone did not establish this behavior.

Connector P2 discussion_r5023237612 also found a real runtime defect: SQLite
TEXT substr hid embedded NUL suffixes, allowing a changed nonce to compare
unchanged. Projections now bound BLOB bytes and decode UTF-8 strictly, refusing
NUL/invalid encoding. Eight field-suffix cases plus the home pin refuse; this
is not a test-only revision. The old TEXT-projection control fails nine cases.

Candidate + DAL: 98 passed / 7.58s before master refresh. Six new controls
caught: each dropped admitted/claimed/uncertain state (one failure each),
>5s cap removed (one), progress handler removed (one), old text projection
restored (nine). New native membership master #289 is merged as 3ec999e;
this branch is rebased onto it for fresh exact-head peer/CI/connector gates.
Final refreshed checks are reported on the PR. Earlier measurements below
remain historical. No status wiring, native adoption, rollout or ownership
authority is added. Progress is folded into the implementation handoff;
standalone context draft #314 remains parked for batching per #8710.

## Original implementation evidence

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
