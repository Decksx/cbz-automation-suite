# Watcher preview-bound admission verifier — 2026-12-17 UTC

verify_watcher_admission is a trusted registry seam, not a route or an absence
proof. It accepts exactly the internal admission keys, requires tool=watcher,
a lowercase SHA256 digest and strict boolean confirmation, and snapshots all
inputs before calling the bounded fresh preview builder. Only the freshly
rebuilt seal matching the expected digest may return its VerifiedRequest;
false confirmation then refuses with CONFIRMATION_REQUIRED. Stale previews
refuse with PREVIEW_STALE before confirmation, matching maintenance ordering.

The actual JobStore must independently prove absence after command readback,
under its existing exclusion, before committing admission. Tests bind this
verifier to a real temporary private ledger and real observer/root/parser with
fixture mutex/scan evidence: absent admits one service row; unknown admits none.
Neither preview nor verified request alone substitutes for that fresh proof.
No runner/watch process is launched by these ledger cases.

Pure tests cover exact/missing shape, tool, digest, boolean typing, stale versus
confirmation, and caller mutation. Six process-local controls catch digest,
confirmation, shallow snapshot, tool selector, exact keys and strict boolean
guards. Exact results are on the PR. Native cases have explicit Windows marks;
pure verifier cases need no native fixture. Initial ledger setup used the wrong
watch-folder override name and failed before opening state; corrected to the
real state_dir.watcher_watch_folder seam. All paths/state/sources are temporary.

Production verifier selection, HTTP Start aliases, supervisor/runner factory
and exact ownership wiring are still pending. SUPPORTED_TOOLS and Start remain
disabled. No protected data, detached launch, deployment or full local suite.
