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

## Cross-role review witness — 2026-12-15

Claude review7750912649 at f6242e6 requested changes for a test gap: its
union-of-all-role-roots mutation survived all 15 new cases. The existing
outside-every-root witness proved an allowlist existed but not role separation.
The runtime role lookup was correct; it is unchanged in this follow-up.

Sixteen new cases put each of the four path parameters under each other role's
root, as both a parser default and an explicit value. Each path is an existing
directory that passes that other role's own policy; the watcher check must
refuse with PATH_OUTSIDE_ROOTS:<parameter role> and identify the parameter.
All filesystem access stays within temporary fixture trees and their ancestors.

Focused path-policy/preview-spec/registry checks now give 93 passed /6.48s
(31 new cases total plus 62 regression). The previously surviving union-of-roots
mutation now gives 16 intended DID NOT RAISE failures /3.79s, 15 deselected.
It is process-local; no runtime files are mutated and no production parser or
watcher is imported. Diff check remains clean. Fresh exact-head re-review and
both CI events/connector are required; f6242e6's findings and gates are historical.
No full suite or production operation. Context #291's review head stays fixed;
this round is recorded in its conversation pending the next new-branch checkpoint.
