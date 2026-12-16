# Fresh watcher-defaults helper payload — 2026-12-16

Implements the payload side of the shape reviewed by Claude in7779869217
(#8477, ACK8482), not its production native transport or registry wiring.

Run the fixed module with the sealed interpreter, -X utf8, environment and cwd.
It accepts an expected entry-source SHA256 and only the four reviewed active
path keys. It bounds source bytes at4 MiB, rechecks the source before executing
and after parser construction, and emits at most64 KiB of UTF-8 JSON with only
those keys (strings/null, at most8192 characters per path). Fixed nonzero exits
replace raw exceptions. Import stdout/stderr are discarded. It never calls main,
discovers WATCH_FOLDER, probes a mutex or runs the watcher.

The helper replaces logging.handlers.RotatingFileHandler with a null factory
BEFORE parent-package discovery or watcher execution. The eager watcher handler
therefore never opens the real watcher log. The original factory is restored
after parsing. The existing LOG_FILE.parent.mkdir is an explicitly accepted
directory-only side effect; no claim is made that preview has no such effect.

Instead of accepting a same-size/same-mtime stale pyc, execute the checked entry
bytes in the canonical scripts.cbz_watcher module namespace/spec. This preserves
relative imports and dataclasses, without running __main__. Transitive modules
are not sealed; the source/path/import race limitations remain point-in-time.
This is still trusted source execution, not a sandbox for arbitrary code.

Validation on source parent085ebd8:
- Final64 passed/7.01s:13 helper cases plus51 collection/path-policy regression.
- Five controls on temporary helper copies each fail one intended assertion:
  log suppression removed, checked compilation replaced by the bytecode loader,
  pre-source hash omitted, post-source hash omitted, wire cap omitted.
  The pre-hash control still refuses at the later check, but its forbidden
  temporary log-directory side effect proves the early boundary independently.
- Fixture tests use inherited Job Object children and temporary source/config/
  logs only. Log-open audit denies even opening an existing log; bytes stay equal.
- Real-host cold-process payload measurements, under registry.environment and
  -X utf8 with protected G:/X:/Tower/watch-root operations and actual log opens
  denied:0.953/0.891/0.875 seconds, exit0, stdout2 bytes (empty active-key set).
  Earlier equivalent measurements were0.813/0.640/0.719; final values above are
  after logging suppression was moved before find_spec.
- An initial audit rejected Python platform._syscmd_ver's subprocess. Its exact
  read-only cmd.exe /c ver probe was then allowed, after inspecting platform.py;
  other subprocess/system calls stayed denied. A diagnostic argv indexing bug
  was corrected before the successful measurements. Neither failed probe counts
  as timing success or a library access. Descendants inherit the harness job.
- These are payload/import measurements, NOT end-to-end native JOB_LIST launch/
  HANDLE_LIST capture/cleanup or the full5-second composition budget. The next
  unit must implement bounded native output capture and retain worker ownership
  until helper, pipe reader and private job settle; timeout/oversize/nonzero
  refuse. No fresh-absence budget changes are made based on these numbers.

No production parser client, route, SUPPORTED_TOOLS extension, Start, deployment
or full local suite is included. Active source copy is retained for review.
