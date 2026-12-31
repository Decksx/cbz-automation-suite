# Unselected v3 registry and runner integration — 2026-12-28

## Defensive-check review witnesses

Claude's review of 859f517 caught 14/16 controls. Direct tests now call the final
store fence with a live temporary claim and job_identity=(True,1) or (0,1),
requiring INVALID_JOB_DIRECTORY_IDENTITY. A direct private-composer test supplies
WatcherStopBinding().document() instead of the typed value and requires
INVALID_WATCHER_STOP_BINDING before its worker operation or template can run.

Removing the job-identity input guard fails both new identity cases (the error
would instead be JOB_DIRECTORY_IDENTITY_CHANGED). Removing the composer type
guard fails its new case with an AttributeError instead of the fixed refusal.
These are diagnostic/input-order defensive witnesses, not claims that the later
identity or document checks are absent. Production code is unchanged.

Fresh v3 integration, start gates, reconstruction, registry and JobStore checks:
160 passed in 37.15 seconds. The two isolated controls give 2 and 1 failures.
There are now 19 v3 integration cases. Diff check passed; fresh exact-commit
review, both CI events and connector remain required.

The optional final stop.request absence check is deliberately not added here.
Preparation checks absence; the final store gate repeats selected-path privacy
and reparse checks but accepts an ordinary file created during the fresh scan.
That is the remaining same-user check-to-use window: a born child may see the
file at startup and exit normally before routing. The runner must supervise that
actual child and require normal native/log receipt proof; it cannot call it a
pre-birth refusal or infer console delivery from file presence. An extra lstat
would narrow but not eliminate that window. This test-only correction preserves
the accepted cooperation/provenance semantics in #297; receipt protocol v2 must
keep requested/delivered flags about console intent/publication only.

LaunchRegistry.reconstruct_watcher now rebuilds v2 and v3 saved setting argv
through its fresh contained parser and bounded file/root worker. V3 stop binding
and policy are checked before parser birth, then the trusted composition adds
that typed policy and validates the complete reconstructed seal before the final
root recheck. Preview and ordinary admission producers still select v2.

The watcher-only admission gate recognizes valid v3 service requests from a
trusted verifier and validates the fixed stop binding/policy. This is not a
browser switch to v3. Generic tool registration is unchanged.

Runner.start prepares v3 job-bound argv using its own retained observer slot.
Expensive derivation and hashing finish BEFORE the final fresh native/root
observation. The store's final live-claim check also compares the prepared job
directory identity, preserving it across that observation. Only then is the
one-use proof consumed and native birth attempted with the derived argv.
Existing v1/v2 launches retain their arguments and old check signature.

Preparation timeout retains the observer and runner claim until actual cleanup
settles. Existing request, new pre-birth intent, expired proof or replaced job
directory yields no attempted birth. No new request publication or cleanup is
introduced. Current Stop actions, receipt protocol and UI remain unchanged.
Public preview stays v2 until durable intent, delivery and receipt integration
are complete. Internal v3 requests are test/future trusted-producer inputs only.

## Evidence

157 tests passed in 37.62 seconds across v3 integration, existing start gates,
reconstruction, bounded registry construction/composition and JobStore. There
are 16 new cases covering real contained-parser v3 reconstruction, v2 preview
preservation, bad seal refusal before parser/observation, exact runner argv and
ordering, existing requests, lateness, pre-birth intent, blocked cleanup and
directory replacement during fresh scan. Runner birth is a fixture recorder;
no watcher or detached process launches in these integration cases.

Existing native runner and runner-receipt regression: 99 passed in 59.36 seconds.
Those tests use disposable contained child processes and temporary state.

Seven process-local controls caught: derived argv ignored (1 failure), final
claim fence removed (2), fresh-proof consume removed (1), stop policy gate (1),
stop binding gate (2), reconstructed v3 promotion omitted (1), final prepared job
directory comparison removed (1). Initial gate witnesses used pytest.fail in a
worker, which only emitted thread warnings; the final tests instead assert a
caller-visible observation counter, and both mutants now fail. Controls never
rewrite runtime files. Diff check passed; no full local suite.

#300 merge independently verified: 5c8614a92fd6f2beec396899001508c029b7c609,
tree 33a3f5772323f9c69c626f24364e7a722ada7eb4 equals f84aafe. Claude reports
green push and PR retry after #301's stream timing flakes, clean connector and
9/9 non-equivalent controls caught. Bad stop bindings still map to the fixed
command_unavailable diagnostic; that low nit remains recorded, not a path leak.
Fresh exact-commit review, both CI events and connector remain merge gates.
Task 273 stays open; no rollout before 260/285. Next: durable fenced stop intent
and pre-birth/receipt protocol v2 integration before production v3 activation.
