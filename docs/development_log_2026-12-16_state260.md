# History-independent startup witness — 2026-12-16

Fixes the scheduler-sensitive comparison in issue260. The former test compared
two perf_counter samples and required full < empty*3+0.5; shared-runner delay
could fail it even when startup did identical work.

The existing1,000-job/3,000-entry regression remains, beyond the former2,000
whole-tree ceiling. Empty history containers exist before the baseline, so the
home's fixed layout is the same. For each startup, instrument Python listdir/
scandir/stat/lstat/open and ACL privacy checks scoped to the temporary home.
Enumerating either history container, or accessing any descendant, fails before
the operation. Fixed containers themselves still receive ordinary privacy and
metadata checks. Operation counts with and without history must be identical,
and positive stat/privacy counts prove those checks ran.

This measures application-level Python filesystem/privacy work, not all native
SQLite/OS I/O or absolute wall-clock latency. No production startup code,
privacy policy, entry ceiling or deadline changes.

Validation:
- Target test1 passed/4.71s; then8 selected startup/ACL/junction/entry-bound
  cases passed/4.07s with the unrelated live watch-folder lookup replaced by
  None in the harness. The target itself pins that dependency to None.
- Four corrected controls inject a history enumeration, per-job lstat, per-job
  privacy check and per-job file open inside the guarded startup window. Each
  fails1 intended 'startup ... accessed job history' assertion before I/O.
- Initial controls accidentally ran during preliminary initialization, before
  containers/guards existed, and failed with missing-path/ACL errors. Those
  are NOT counted as detections. The corrected harness gates only the guarded
  startup window and all four intended assertions are observed.
- All state/history/ACL/junction fixtures are temporary. No real watch root,
  protected G:/X:/Tower data, deployment or full local suite was used.

Source parent is #263 merge c3c7ca6. Claude #8497 ACK8501; independently verified
#263's complete approved delta and both file blobs, and swarm #294's merged tree
against d7376c6. Native transport #264 at304e79f is already awaiting review;
registry/reconstruction/HTTP/factory/ownership remain next after transport.
