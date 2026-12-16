# Bounded watcher preview encoding — 2026-12-16

LaunchRegistry.preview_watcher builds the internal Preview and its encoded
contract response inside the same observer operation as file/root composition.
The response includes seal_digest, display, dry_run, readonly, effects, the
fresh schema's stop policy, and the same-root watch_folder. It contains no seal
or environment. The internal request retains the seal for future trusted use.

The private composition seam accepts a trusted projection, never JSON-selected.
It runs after file validation and BEFORE the final physical root recheck, with
deadline/cancellation checks on both sides. This matters because seal_document
can perform filesystem checks. The caller receives response bytes; a future
HTTP route can send them without reconstructing the spec or touching storage.
The existing prepare_watcher spec-only interface remains compatible.

Four new cases cover exact response fields/digest, worker-only encoding, final
root-check order, a blocked encoder retaining the slot after timeout, and fixed
exception diagnostics. Focused run: 58 passed / 6.92s across encoding,
construction, bounded composition and launch registry. Three process-local
controls each fail one intended test: encode outside the worker, root check
before encoding, omit watch_folder. Runtime files were not edited for controls.
An initial test-only digest verification still used its worker-only encoder
tripwire on the main thread; the test restores that patch before independent
verification. That initial failure is not a runtime finding.

No public route, supported-tool activation, admission, reconstruction, factory
or ownership enablement occurs. No native absence proof or cached authority is
created. Point-in-time file/root/transitive-import limitations remain. No live
watcher, protected data, detached launch, deployment or full local suite.
Reconstruction and HTTP/factories/ownership remain next; Start stays disabled.

Issue #267 is closed as the merged #268 fixture correction, not a measured
root-cause fix for the original CI delay. Issue #257 remains open separately.
