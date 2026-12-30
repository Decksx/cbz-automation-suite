# Activate graceful Stop for new watcher jobs

This is the next integration step in David's approved short plan (#9047).
The production LaunchRegistry now supplies the existing WatcherStopBinding
when building a new watcher preview/admission. New jobs have seal version 3
and watcher-graceful-v1 policy, so the merged Stop endpoint can accept their
requests and the merged runner can deliver the job-relative stop file.

Reconstruction still follows the saved version. An old v2 command keeps its
wait policy; it is not silently upgraded. Old v2 Stop refusal remains covered
by the existing endpoint tests. Maintenance and the low-level v2 template
composition remain unchanged. Preview text now points to Stop watcher on the
Watcher card and retains the warning that closing the console leaves it running.

Tests assert the production registry's v3 binding, preview serialization and
v2 reconstruction. Both real Start aliases now use the actual registry,
supervisor and temporary ledger, then a fixture claim proves the resulting
stored command is accepted by POST /api/watcher/stop. Detached runner birth
is a recorder; no real watcher or library is touched in these checks.

Validation: 168 passed in 31.03 seconds across registry construction, preview
serialization/routes, Start routes, v3 runner integration and Stop routes.
Two process-local controls are caught: disabling the new-job binding fails
the v3 registry assertion; forcing it onto old commands fails the v2
reconstruction case. Diff check passes. No full local suite was run.

Base #313 merge 03b5a92 was fetched independently. Full tree
b1fbb0f28fa25802b4e58db6da4a344f65e31e0a equals reviewed 9de42b0. Claude
reports both events green (52792885476/52792897671), clean connector and
board 303 done. #314 was code-approved at de0ea6d (review 8227670072).

Remaining deliverables are the explicit Force-stop backend, real temporary
watcher acceptance and Claude-owned desktop deployment. The earlier extra
edge-case branch stays shelved. Existing unusual failures can remain uncertain
under the agreed narrower scope; this change adds no new recovery protocol.
Review, both CI events and clean connector on this PR's head precede merge.
