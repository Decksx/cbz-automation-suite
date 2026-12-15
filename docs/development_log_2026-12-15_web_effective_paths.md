# M6b effective watcher paths — 2026-12-15

The watcher schema deliberately omits blank optional paths, but the parser still
selects destinations. check_watcher_paths validates each active schema path,
using the trusted parser default only for an omitted value. It returns a copy
that preserves None for omitted paths, so argv parity and seal arguments do
not acquire flags. Explicit paths retain normalisation. Refusals identify the
schema parameter; missing, invalid, outside-role, missing-directory, wrong-kind
and inaccessible defaults fail closed. Inactive paths are never looked up.

This is a trusted building block, not integrated registry/HTTP enablement.
The future caller must first validate/hash the source, construct the trusted
parser, and execute this potentially blocking policy in the shared bounded
registry worker alongside consistent file/root binding. Parser/source freshness,
admission, reconstruction, factories and exact ownership remain next.
SUPPORTED_TOOLS is unchanged and watcher Start remains disabled. No extra
CLI-only option/default receives a new role. Existing point-in-time path
replacement and check-to-import limitations still apply.

Validation on master 0dd50ef plus this change:

- 77 passed / 6.05s: new watcher paths, path policy, watcher preview-spec and
  launch registry files. Fifteen cases are new; the other 62 are regression.
- The real build_argument_parser function is extracted alone from the tracked
  source and compiled with temporary constants. This checks parser destinations
  without importing the watcher or evaluating production configuration.
- Four in-memory mutations are caught by intended witnesses: omitted-default
  validation skipped (4 failures), omitted paths filled into emitted values
  (1), inactive check removed (1), parameter attribution removed (4).
- The first mutation harness invocation lacked the repository on sys.path and
  failed before collection; those are not mutation detections. The corrected
  harness uses the scratch checkout and all four controls complete as above.
- Temporary filesystem paths only; no real watcher, production library,
  native birth, detached acceptance, browser test or full local suite.
  CI is the full-suite gate; independent exact-head review remains required.

Source and test files are new LF files; diff check is clean. The feature
checkout is retained while review is active. Once a context head is handed
off for review, later checkpoints go on a new branch from main, per Claude
#8412, to avoid the #289 merge/update race. #290 merge6566882 has independently
verified full-tree equality to its reviewed 154e055.
