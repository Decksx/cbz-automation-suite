# Claimed Stop before any launch attempt — 2026-12-30

RunnerClaim now retains the complete row captured at its successful commit.
Runner copies that trusted snapshot rather than reading a row that concurrent
intent may already have advanced. A missing snapshot grants no new Stop proof.
This supports intent before the first command read as well as at the final
pre-create gate without reconstructing the earlier generation from child-null
fields or an event timestamp.

If startup catches an exact accepted Stop transition while attempted is still
False, it dispatches an owned prebirth_stop operation. That worker first waits
for actual owned observer cleanup. It then adopts the intent and authenticates
the same live physical claim, claimed row, v3 policy and matching intent event.
Only a retained never-attempted flag qualifies; attempted/unknown values and
recorded child metadata refuse. No native launch or signal file is created.
No child here means the target tool; any separately owned observation/parser
helper cleanup must actually finish before this receipt is published.

## Receipt before terminal refusal

The worker records stop_before_birth_proven with the real runner actor, intent
generation and proof=never_attempted. This durable assertion comes from live
control flow, not an empty child column. It publishes a private canonical
receipt through exclusive temp creation, fsync, non-replacing rename and
readback/validation. The receipt is protocol v2, kind=prebirth_stop, state=refused,
outcome=OPERATOR_STOP_BEFORE_TOOL, requested=true and delivered=false. Child,
exit code, native job name, logs and descendants are null. Home identity,
command/seal digests, runner identity, intent and no-birth event/time are bound.

Only after that complete receipt validates does a short live-claim/full-row
transaction mark refused and record its hash. The runner collects that result
as terminal refusal and releases its claim only after the worker/observer are
actually settled. Receipt time cannot precede the no-birth proof or exceed the
terminal commit's clock. Existing writing/holding semantics stay intact.

Partial file publication or terminal persistence failure keeps admission held,
with artifacts and durable evidence intact. No file is deleted/overwritten to
force retry. The byte validator rejects wrong child/delivery/kind/home/log
fields and missing/foreign/future/duplicate no-birth evidence. It grants no
native authority or ledger promotion on its own.

## Deliberate remaining scope

This implements only a live claimed runner that never attempted native launch.
An adapter's explicit no-child result after an attempted launch is still held
uncertain if concurrent intent advanced the generation. Admitted/no-runner
refusal, mark_running races and later publication windows also remain separate.
The generic dead-owner reconciler still requires a recorded child for its exit
receipt path, so it does NOT automatically import this new claimed receipt.
Partial pre-birth receipt recovery remains conservative uncertainty until that
fresh-native-proof branch is implemented. No empty child field or file presence
can promote a result. Public graceful Stop and production v3 selection stay off.

## Evidence

Final pre-birth/v3 integration/JobStore checks: **97 passed in 63.52 seconds**,
including 28 new pre-birth cases. Existing native runner/receipt/start-gate
regression: **134 passed in 113.83 seconds**. No full local suite.
Cases cover intent before command read/final gate, cleanup retention before
receipt publication, no native calls, real private claims, partial fsync/commit
failures, forbidden child metadata, canonical tampering, intent binding and
receipt/commit time fences. Launch is a fixture recorder, never a live watcher.

Sixteen process-local controls are caught: no-attempt guard (3 failures),
early/later child checks (1 each), producer actor/generation/details proof (1
each), canonical bytes (5), fsync (1), initial/final row fences (1 each), durable
proof event (1), claim snapshot (2), runner dispatch (2), producer intent check
(1), receipt time (1), terminal time (1). The early readback is layered by the
following canonical validation. Controls do not rewrite runtime files.

An initial intent fault test patched the readonly DAL scope, missing the
producer's write connection; that baseline failed and was discarded. The final
witness wraps the actual write transaction, delegates writes and verifies no
no-birth event is appended. Its baseline passes and bypassed guard fails.
Diff check passes; exact-head review, both CI events and clean connector remain
merge gates.

Base #311 merge 42e8020 and reviewed 1389b51 independently share tree
648adb569565110c496a10750b0f029c7bcd3a5d. Claude reports both events green
(52678586817/52678592378), clean connector and no threads; board 300 is done.
This resumes Stop work only after that fix-forward. Task 273 remains open and
desktop deployment stays separately Claude-owned; no live process is changed.
