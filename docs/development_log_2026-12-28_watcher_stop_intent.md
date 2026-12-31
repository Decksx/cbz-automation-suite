# Internal durable watcher Stop intent — 2026-12-28

## Review follow-up — 2026-12-30

Claude requested two test corrections at 52dce4b (review 8204497472).
The state cases now pin admitted's WATCHER_PREBIRTH_STOP_NOT_READY and
uncertain's NotStoppable type, NOT_STOPPABLE code and RECHECK_REQUIRED reason.
The terminal case still requires an unchanged row. Two additional cases rewrite
the temporary command and ledger consistently, including both digests, with
either kind=task or a v3 stop_policy=wait. Each first proves _command_document
accepts the bytes, then requires INVALID_WATCHER_START_REQUEST and no intent or
event. These reach binding_for rather than failing an earlier digest check.

Removing the uncertain branch now fails its exact-state case (1 failure).
Removing binding_for now fails both digest-consistent cases (2 failures).
These process-local controls do not rewrite runtime files. Fresh checks across
intent, JobActions and JobStore: **156 passed in 36.97 seconds**, including the
20 intent cases. Diff check passes. Runtime bytes are unchanged from 52dce4b.

Claude's three surviving SQL controls (rowcount, the IS NULL condition and the
UPDATE's version condition) are layered by admission exclusion and the complete
row recheck in the same write transaction. They remain defense in depth, as
accepted in that review. The helper remains unwired: runner refresh still fences
on accepted intent, so exact-claim adoption must precede any public caller.

The connector retry completed clean on old head 52dce4b after its initial usage
limit failure. That result and the old green CI do not cover these test changes.
Fresh exact-head peer review, both CI events and clean connector remain required.
No desktop rollout before 260/285.

## Boundary and behavior

The internal record_stop_intent helper records one attributed Stop request for a
claimed or running v3 graceful watcher. It retains the holding state, command and
process identities, runner claim and admission. Acceptance sets stop_requested_ms
and increments state_version in the same transaction as operator_stop_requested.
An event-write failure rolls back the row and version. An old-version repeat is
fenced; a current-version repeat returns the unchanged row without command I/O.

The helper reuses action input/fence validation and admission exclusion. It reads
only the selected bounded command outside a write transaction, validates its
ledger/seal binding and watcher policy, and repeats selected-path privacy checks.
The short write transaction rechecks the entire row, including identities that
are not part of the browser's version fence. It does no native observation,
claim acquisition, signal publication, terminal transition or admission release.
This intent is not source/interpreter/registry revalidation or launch authority.

This is deliberately an internal, unwired step toward contract #297. JobActions,
HTTP, Supervisor, runner refresh, receipt handling and the page are unchanged.
The current runner cannot yet adopt the intent's newer generation safely, so no
public caller receives the new path. Admitted v3 intent is also refused internally
until the no-child branch of receipt protocol v2 is implemented. Terminal rows
keep fenced unchanged behavior; uncertain rows require recheck; v2 wait watchers
cannot gain this intent. Public preview/admission producers still select v2.

Next: exact-claim adoption of the specific intent transition, retained runner
delivery and receipt protocol v2 (including admitted and claimed pre-birth
proof). Only after those seams and their race tests exist may public Stop and v3
production selection be wired. Claimed does not prove no child: a native launch
may have happened before mark_running. This helper makes no such inference.

## Evidence

Final focused run: **154 passed in 33.34 seconds**, across the new intent file,
existing JobActions and JobStore. The intent file adds 18 Windows-only cases.
They use real private temporary ledgers and a current-process runner claim;
watcher birth remains a fixture recorder. Cases cover claimed/running durability,
old and current repeats, wrong nonce/version, concurrent acceptance, row movement
during command validation, transactional rollback, command corruption, a real
junction introduced during command validation, v2 refusal and unchanged public
Stop. The junction is removed and the original job directory restored before
claim cleanup. No real watcher or production intake is used.

Eight process-local mutation controls are caught; runtime files are not rewritten:

| Change | Failing cases |
| --- | ---: |
| Omit the attributed intent event | 2 |
| Omit the state-version increment | 3 |
| Do not persist the request timestamp | 2 |
| Skip the complete-row recheck | 1 (identity change without version change) |
| Accept a v2 wait watcher | 1 |
| Drop current-version idempotency | 2 |
| Ignore the shared nonce/version fence | 1 |
| Skip the privacy recheck after command validation | 1 (real junction) |

The initial 17-case focused run gave 153 passed in 32.11 seconds; the final run
adds the junction witness. No full local
suite was run; both exact-commit CI events and a fresh clean connector remain
merge gates alongside Claude's review.

## Verified base and retained gaps

Base #302 independently matches Claude's merge receipt: master
d2ed8bb1527de46c77616eb5fa1f5ba2f71a252c has tree
e1f22e84d6fab7b025b8dd8153e3c7abc624cd30, equal to reviewed d0bc7cf.
Board 291 is done. Claude reports both CI events green, clean connector and
16/16 controls caught. The deferred final stop.request lstat remains as documented
in #302: a same-user file may appear after preparation, and any born child must
be supervised to normal native/log proof. Presence cannot establish console
delivery or no-child proof.

#301 remains the recorded stream timing flake. The low diagnostic nit from #300
(bad stop binding maps to command_unavailable) stays recorded. Neither is changed
here. Task 273 remains open. No desktop rollout before 260/285; David's existing
task 285 is still the operator prerequisite, with no duplicate request added.
