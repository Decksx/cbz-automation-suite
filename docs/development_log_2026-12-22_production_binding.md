# Production registry/observer binding — 2026-12-22 UTC

RegistryBindings selects watcher-specific verification and reconstruction using
one trusted observer identity. Maintenance delegates to its existing registry
methods. The server constructs the shared observer before its Supervisor, binds
the verifier to it and passes that SAME object as watcher_start_observer. Legacy
maintenance observation stays unknown; fresh watcher evidence cannot authorize
writing maintenance jobs.

The runner entry point creates its own observer and binds reconstruction to it,
passing the same instance into Runner.start. The early ownership guard from
#279 therefore covers reconstruction and pre-birth proof. A finally block also
closes/waits on observer cleanup if startup or run raises, before process exit.
No serialized request chooses a callback, observer or import target.

Focused pre-integration checks: 64 passed / 19.91s across binding/verifier/gates.
Twelve new cases include real build_server wiring over a temporary private
state directory and runner-main orchestration with a birth-free runner double.
Pure selection/main cases need no Windows fixture; the real server case has an
explicit Windows mark. Five process-local controls are caught: wrong verifier
dispatch (1), wrong reconstruction dispatch (1), missing server fresh observer
(1), missing runner observer (3), skipped outer cleanup (3). Repository runtime
bytes were not edited by controls. Final integrated checks are on the PR.

This dependency wiring does NOT enable Start HTTP aliases, change launchable or
SUPPORTED_TOOLS, or add ownership projection. Preview is live in source from
#278; its form stays preview-only. Start routes/metadata and exact console-owned
watcher projection remain next. No protected library operation, real watcher
birth, detached launch, deployment or full local suite occurs in these checks.
