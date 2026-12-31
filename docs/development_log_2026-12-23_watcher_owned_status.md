# Console ownership in watcher status — 2026-12-23

## Non-definite scan refusal witness

Claude's review of 7687265 found that removing the definite-scan restriction
from the external exception survived. The earlier scan conflict cases used a
present mutex, which already gave unverified as the base verdict. They did not
pin the holding-candidate/clear-scan/absent-mutex combination.

Two new cases retain the real holding row: clear plus absent mutex, and
suspicious plus present mutex. Both require unverified/unverified, null PID/job
ID and the fixed console_owner_unverified reason. Removing only the external
exception's scan.kind == 'definite' predicate fails both: the clear case becomes
stopped/none; the suspicious case loses the console uncertainty reason.

Fresh status, observer, fresh absence and server wiring regression: 74 passed
in 4.29 seconds. The isolated control failed both new cases. Production code
is unchanged. Diff check passed. Fresh exact-commit review, both CI events and
connector remain Claude's gates. The optional constructor guard witness stays
a low finding per review 8013453251; rollout still waits for board task 260.

The server now builds its WatcherObserver with an OwnershipReader bound to the
same pinned state home and identity as its supervisor. Construction does no
ledger, command, native or root I/O. All ownership reads run inside the existing
retained observation worker, using its deadline and cancellation event.
Runner-side fresh-absence observers remain separate.

observe() samples root, mutex and scan, then requests ownership when the mutex
and scan are known. Verified evidence yields running/console, exact child PID
and job ID. No candidate preserves the native verdict. A definite different
PID remains external. Unprovable command/claim/native/candidate evidence yields
unverified, with the fixed console_owner_unverified reason and no job ID.
Unknown mutex/scan evidence retains unknown and never requests ownership.
The physical root is checked again before any projection is populated.

GET keeps its exact 12 keys; display_command stays null. Existing provenance
values watch_root/mutex/cim stay compatible with the card; owner=console and
job_id carry the additional attribution. No paths, raw native diagnostics,
command JSON or control handles enter the response. The five-second display
cache retains the original observation time. It grants no admission authority.
Fresh absence continues to bypass that cache and uses the same single worker;
an uncertain candidate cannot become stopped/none. Existing ledger compatibility
and the runner's pre-birth proof remain required.

## Verification

Observer/status, fresh absence, server wiring, routes and ownership regression:
131 passed in 7.01 seconds. After adding the bad-command case, all 15 new status
cases passed in 1.67 seconds. The authenticated route uses the real worker and
real temporary candidate/command/source/root/claim composition with fixed native
results; no admission/recovery service is used. Cache, unknown precedence,
external PID conflict, released claim, corrupt command, final root refusal and
blocked worker retention have witnesses. The real server wiring test pins both
ownership readers to the same candidate reader and state identity.

Watcher-card browser, Start routes and Start gates: 152 passed in 116.32
seconds. The existing card accepts the unchanged DTO and owner vocabulary.

Six process-local controls caught: console projection removed (3 failures),
refusal ignored (1), different-PID external verdict lost (1), ownership omitted
from the worker call (3), ownership omitted from factory output (1), final
observer root check removed (1). Runtime files were never rewritten by controls.
Diff check passed. Exact-commit peer review, both CI events, clean connector and
pinned merge/parity remain required. No full local suite.

Progress: #293 merged 5da3d72094305024ceb9c360dacca130fffc22c3. Its tree
b631285e3ff716890e68d61a36eb3b719cdd149c independently equals 81251b1.
Claude reports both CI events green, clean connector and 21/23 mutants caught.
Board task 282 is done. No rollout before task 260. Draft context PR 314 stays
parked; implementation evidence is recorded here. Catalogue/browser Start
activation and remaining lifecycle work follow this ownership integration.
