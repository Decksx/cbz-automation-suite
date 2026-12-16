# Native fresh-defaults transport — 2026-12-16

Implements the parent side after helper payload #262. The client uses the sealed
interpreter, -X utf8, environment and cwd with one fixed module/argument shape
and a fresh private native job. No shell, detached/breakaway mode, browser-chosen
callback/executable or in-process watcher import is added.

The owned byte-collection loop is extracted from watcher_collect for reuse.
CIM retains its1MiB ceiling, parser and fixed exit reasons; defaults uses64KiB.
Both retain helper/reader/handles until root exit, job zero, reader EOF/join and
successful native close. Overflow/timeout/cancellation kills only that helper's
owned job; unsettled cleanup keeps the shared observer slot, even after timeout.

Defaults requires exit0 AND exactly one UTF-8 JSON object with exactly the
requested active keys. Empty stdout (including import SystemExit(0)), trailing
documents, duplicate/missing/extra keys, wrong value types, NUL/oversized paths,
nonzero exits and timeout refuse with fixed diagnostics, never stderr text.
A final deadline/cancellation check also covers decoding.

The missing payload-origin witness from Claude #8490 is added: an earlier
synthetic scripts package must refuse before entry execution/log-directory
creation. The helper/runtime origin guard itself is unchanged.

Validation:
-155 passed/9.59s across client/payload/CIM/observer/root/fresh/registry files;
  24 additional cases (23 client plus1 origin) and131 regression.
- Five controls caught1 intended failure each: accepting nonzero exit, omitting
  exact-key validation, ignoring duplicate keys, raising the parent cap to the
  CIM ceiling, and dropping the origin check. The cap control times out instead
  of promptly refusing overflow; its changed reason is the detection.
- Native temporary-helper cases prove clean success, SystemExit(0)/empty refusal,
  and timeout with a descendant, with exact helper process gone/private job
  absent afterward. Cleanup-stall control proves no shared-slot replacement.
- Full real-host composition measurements:1.735/0.906/0.906 seconds under the
  unchanged5-second observer budget. They include configured-source hash,
  temporary root discovery, native JOB_LIST/HANDLE_LIST helper launch, real
  watcher parser import graph, bounded capture, job/pipe/handle cleanup,
  interpreter/source/schema rehash, and final physical root recheck.
  Each result binds the temporary root and proves helper/process/job gone.
- Measurement uses a separate scratch worktree with only WATCH_FOLDER redirected
  to its temporary intake, plus these transport modules. An audit-only wrapper
  invokes the fixed helper with the same interpreter flags/env/cwd, blocks
  protected G:/X:/Tower/watch-root child operations and real log opens, and allows
  only Python platform's read-only cmd.exe /c ver probe. Parent root I/O is solely
  that temporary intake. Active keys are empty for this real-graph measurement;
  native temporary-source tests exercise non-empty data. These are3 host
  observations, not a worst-case guarantee for all keys/storage.
- Measurement files: scratch parser_transport_timing.json and
  measure_parser_transport.py; the unique measurement copy is retained as PR
  evidence, with owned native helpers settled and no registration created.

No5-second budget extension, production root/library operation, real watcher
main, watcher scan/mutex, detached acceptance, deployment or full local suite.
Registry template/reconstruction wiring, HTTP/factories and exact ownership
remain next; this client is not exposed by routes or SUPPORTED_TOOLS.
