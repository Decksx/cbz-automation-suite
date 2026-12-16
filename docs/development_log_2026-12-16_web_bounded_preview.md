# Bounded watcher file/root composition — 2026-12-16

Continued the prepared change on comic master5b655105c3800e0dc2ea42bc26703705972543a1.
That #253 merge has an empty full-tree diff from approvedea43e33; Claude's
receipt7751291606 records both green events and exact-head connector. Its
cross-role gap was resolved, not waived. #8428 ACK8433; David's resume #8444
ACK8448 and scratch permission #8434 ACK8449.

The new prepare_watcher_spec supplies one private trusted composition operation
to WatcherObserver's common display/fresh/root worker. It hashes the configured
source BEFORE root discovery, runs the trusted template builder inside that
same slot, compares the source seal to the initial hash, validates all three
file seals by rehashing, and rechecks root identity LAST. It returns a typed
PreparedWatcherSpec with the spec and that root's display path, not native
absence evidence. The display cache is neither consumed nor replaced.

The existing five-second budget, no-queue rule, retained live-worker slot and
shutdown ownership also cover this operation. Busy callers refuse; timeouts
discard late results without creating replacement threads. The caller rechecks
deadline/clock direction and cancellation before returning a candidate.
Parameter refusals retain their key; unclassified exceptions have the fixed
watcher_preview_failed diagnostic, with no raw path text.

This is a private trusted-builder seam, not a browser-selected callback API.
The future registry must put schema/parser/parameter/path-policy construction
inside that builder, after source checks; it must not perform those blocking
steps in an HTTP thread before calling this function. Production registry
construction/reconstruction, HTTP/factories, serialization and exact ownership
still remain. No route, SUPPORTED_TOOLS or Start is enabled. The established
point-in-time file/path/root and check-to-import/external-start windows remain;
there is no atomic source freeze or absence authority. No admission lock may
be acquired in the observation worker.

Validation:
- Final captured focused run: 160 passed /10.17s, 17 new and143 regression,
  seven registry/root/fresh/observer/preview-spec/path/launch-registry files.
  Log: scratch bounded_preview_final_tests.txt. An earlier post-edit invocation
  lost its final session output across the wake; no result is inferred from it.
- Five process-local controls are caught on intended witnesses: source/hash
  consistency removed (1), final root recheck removed (1), foreign source
  guard removed (1), final file rehash bypassed (2), caller deadline guard
  bypassed (3). All use temporary fixture files; no on-disk mutant is written.
- The first foreign-source control was layered by a later missing-file recheck.
  Its witness was tightened to recheck the unchanged physical fixture; removing
  initial attribution now produces DID NOT RAISE, not another refusal reason.
- Real temporary root/source identity; same-size edits with preserved timestamps,
  changed interpreter/schema, stalls at source hash/build/file validation/root
  recheck, slot contention, cache isolation, closed observer and clock reversal.
- No production watcher/parser import, native process birth, real scan/mutex,
  protected data, detached acceptance, browser or full local suite. CI is the
  full-suite gate. Diff check clean; independent exact-head review is required.

The active feature copy is retained. Future context checkpoints use a new branch
from actual main once a previous head is handed off; no reviewed context head
will receive this receipt as an extra push.
