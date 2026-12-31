# Watcher Start catalogue activation — 2026-12-28

## Catalogue regression correction

Claude's review of 215fb64 found a missed assertion outside the edited test
files. Push 52340592197 and pull_request 52340631958 both failed deterministically
in test_m4c_tool_routes::test_list_and_detail, which still expected the watcher
to be preview-only. It now expects launchable=True and previewable=True.

Because maintenance and watcher are the only shipped schemas, that corrected
assertion alone cannot catch a blanket launchable=True catalogue. A new case
inserts a validated but unwired schema into the temporary registry, then requires
the real list and detail to agree on launchable=False and previewable=False.
The every-tool-launchable in-memory mutant fails that new case; the updated
list/detail test passes under the mutant. No production code changed.

Fresh m4c tool routes, watcher preview routes and Start routes: 158 passed in
14.11 seconds. The isolated mutant gives 1 failed and 1 passed. Diff check is
clean. The unrelated push start-gates timing failure remains recorded on #290;
no unchanged-head retry is requested here. Fresh exact-commit review, both CI
events, connector and pinned merge remain Claude's gates.

The catalogue now marks the watcher launchable through DEDICATED_START_TOOLS.
The generic LaunchRegistry SUPPORTED_TOOLS remains maintenance-only. Both list
and detail expose the same summary, while watcher preview and Start continue
through their dedicated bounded verifier/admission routes. The existing page
offers normal-run confirmation and enables Run after confirmation. No new
request field, admission path, native launch option or browser script is added.

The real-browser integration replaces the previous real-preview-only case.
It serves the real catalogue, schema/detail, preview and Start over a temporary
registry/source/root, real observer, RegistryBindings, Supervisor and private
JobStore. Only status/jobs card requests are routed. Native scan/mutex evidence
is fixed and runner spawn is recorded; no watcher or detached process launches.

Three modes first cache a stopped observation. After preview, fresh evidence is
clear, definite-running or unknown. The page requires confirmation and sends
exactly one params/seal_digest/confirm_normal_run envelope. Clear admits one
temporary watcher row and records one spawn. Running and unknown refuse with
409 WATCHER_RUNNING, no row and no spawn, despite the clear display cache.
A second dispatched Run click sends no request because the preview is spent.
All three see two scans: the cached clear observation and fresh admission.

## Verification

The three real-browser modes passed in 30.83 seconds. Backend preview routes,
Start routes, schema and reconstruction checks: 221 passed in 29.31 seconds.
An isolated in-memory control removes only watcher launchability from the real
catalogue summary while preserving previewability. The clear-case real browser
fails at the visible-confirmation assertion, proving it consumes that flag;
the control produced one failure in 21.00 seconds. It never rewrites runtime
files. Preview-only fallback fixtures remain as regression cases.

Full watcher-form and tools-browser regression: 35 passed in 127.41 seconds.
Diff check passed. No JavaScript change is required; the existing form consumes
the real catalogue flag and sends the dedicated watcher Start request.

This is the source change that makes Run reachable. Before desktop rollout,
board task 260 must correct the Stop CBZ Console shortcut confirmation: closing
the console does not stop admitted jobs or the detached watcher. No console
watcher Stop is introduced here. Exact-commit review, both CI events, a clean
connector and pinned merge/parity remain required. No deployment or full local
suite is performed by this unit.

Progress: #294 merged as ff453f5ecb4987c95de192703889221d185f3db9. Its tree
8f08b441052f01a4e1da5560f76d346a2d23b264 independently equals bab859e.
GitHub confirms the merge. Claude reports 1076 related local passes, both CI
events green, clean connector and 11/14 controls caught. Board task 271 is done;
251 continues with this Start activation. Draft context PR 314 stays parked.
