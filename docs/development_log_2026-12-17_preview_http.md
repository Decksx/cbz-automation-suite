# Authenticated watcher preview route — 2026-12-17 UTC

POST /api/tools/watcher/preview accepts exactly {params}. The normal Host,
cookie-plus-key session, same-origin JSON/CSRF/body-cap/command-field gates run
first. Query overrides and extra top-level fields refuse. It uses app.tools and
app.watcher, already wired by build_server, to call preview_watcher; the response
is the worker's encoded bytes, with no request-thread sealing or serialization.

200 fields: seal_digest, display, dry_run=false, readonly=false,
effects=[service], stop (fresh schema policy), watch_folder (display-only).
Failures preserve existing parameter-key details (422 INVALID_PARAMETERS),
invalid shape (422 INVALID_REQUEST), and fixed 503 TOOL_UNAVAILABLE for missing,
busy/timed-out observer or storage failures. Auth/Host/CSRF errors keep common
status codes. Cache-Control is no-store. Preview never accesses jobs/ledger.

This is preview only. /api/tools/watcher/runs now explicitly refuses before
supervisor submission; /api/watcher/start is absent. SUPPORTED_TOOLS and
launchable=false, admission, ownership, factories and health stay unchanged.
Start route and owned launch wiring remain next; no GUI Start is enabled here.

77 tests passed/10.40s across preview routes, maintenance routes and watcher
status. New route cases cover every common gate, exact request/method/query,
already-encoded output, fixed errors and field details. A Windows-marked real
registry/observer/parser/root case uses temporary sources/roots and trips any
job access, checks exact response bytes/root and both run refusals. Pure route
cases need no native fixture. Process-local controls recorded on the PR cover
dispatcher selection, encoding, error mapping, run guard and query refusal.
No browser, full local suite, protected data, detached birth or deployment.
