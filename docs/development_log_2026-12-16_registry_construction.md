# Watcher registry construction — 2026-12-16

Continues from #264 merge b6c7e6aab8763fb0010eda52c2c8a87fa7dee2da.
Independent verification confirms parent c3c7ca6, all five changed blobs equal
304e79f, and the complete binary delta equals 1e210e0..304e79f (SHA256
0055757702349a97245d121931d612164f02e1b42bc16072307f1713d668f6bd).

LaunchRegistry.prepare_watcher now constructs a private PreparedWatcherSpec in
the existing five-second observer slot. It snapshots caller parameters before
the worker starts. Fresh schema bytes are parsed and restricted to the fixed
watcher module/parser/service contract; the constructor's schema cache is not
authority. Parameter resolution, native parser-default discovery, active-path
policy, trusted argv/environment and interpreter/source/schema seals all run
inside that bounded operation. The cwd is the sealed source's repository.

The source-aware private builder receives the source seal taken BEFORE root
discovery, plus the common deadline/cancellation event. The native helper checks
that exact hash before executing source. It returns only active omitted path
defaults; explicit values use their own role policy, and omitted values stay
omitted in argv. No watcher import occurs in the console process. Existing
composition rehashes every sealed file and rechecks the physical root LAST.
The original zero-argument trusted-builder interface remains compatible.

This returns an internal spec, not a serialized preview or absence proof.
SUPPORTED_TOOLS, public preview/admission/reconstruction, HTTP/factories and
Start remain unchanged. Production reconstruction and route/ownership wiring
are next. Future HTTP serialization must also stay inside a bounded operation:
seal_document can perform filesystem checks. File/path/root consistency remains
point-in-time, not an atomic freeze of source or transitive imports.

Validation:

- 192 focused tests passed / 12.53s across construction, bounded composition,
  launch registry, schema/argv parity, defaults transport and effective paths.
- Twelve construction cases use a temporary repository, temporary role roots,
  the real build_argument_parser function extracted by AST, and the actual
  contained native helper. Parent import and preview scan are tripwired.
  They cover omitted/explicit/inactive paths, schema freshness, source drift,
  final schema rehash, parameter snapshot and continued public-tool refusal.
- Eleven transport guard cases cover relative/wrong-type interpreter/cwd,
  invalid hashes/keys/duplicates, and deadline/cancellation after decoding.
- Seven process-local controls caught their intended witnesses: using a later
  source hash (1), cached schema (1), bypassed path policy (1), shallow parameter
  snapshot (1), missing absolute interpreter check (1), missing absolute cwd
  check (1), and missing final deadline/cancellation check (2). Runtime files
  were never edited for controls. An initial snapshot-test draft used the wrong
  schema key; that failure/control is not counted. The corrected normal case
  passes and the shallow-copy control fails on the injected invalid model.
- No real watcher main, protected root/library operation, scan/mutex, detached
  birth, deployment or full local suite. CI remains the full-suite gate.

The shared worker retains ownership during native cleanup stalls; these changes
do not extend its budget, create a second worker or acquire admission exclusion.
The absolute-path and final deadline witnesses close the non-blocking #264
review notes. Other input checks remain layered by the helper's own argparse.
