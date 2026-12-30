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

## Review follow-up — hive 9016

The cleanup witness now synchronizes on the worker entering wait_closed or the
receipt producer. It holds the real helper alive and requires the cleanup wait
to be reached before any publication. The producer hook also requires the
helper thread to have exited. Replacing cleanup with pass fails deterministically.

Additional cases pin the setup-exception refusal, all four pre-existing artifact
names, both explicit publication privacy checks, duplicate proof refusal and the
producer's exact intent details. Direct validator cases cover duplicate/moved or
malformed intent evidence, proof versions beyond the row, a digest-consistent v2
seal or wrong classification, and a float ended_ms. Read proxies leave historical
ledger events untouched; command-tamper cases modify only temporary fixture data.

The proof details and receipt evidence now include pre_attempt_exception: the
startup exception class name, or null for a direct producer call. Runner captures
the name before its exception scope ends; it does not retain exception text.
An unrelated OSError startup failure with accepted intent has a real receipt
witness. The validator rejects an invalid diagnostic type.

Fifteen follow-up controls are caught: cleanup, setup-except, artifact refusal
(all four cases), each privacy check, duplicate proof, producer intent details,
validator intent count/time/details, future intent generation, exception type,
v2 policy, binding classification and integer ended_ms. These are process-local
controls; no runtime source is rewritten. The baseline prebirth/v3/JobStore set
passed 114 checks in 33.80 seconds before adding the unrelated-failure case.
The final prebirth/native-runner/runner-receipts/start-gates set passes **180
checks in 66.35 seconds**, including all **46** prebirth cases. No full local
suite was run. Diff check passes.

The first new command-tamper baseline correctly failed COMMAND_LEDGER_MISMATCH:
it had updated digests but not seal_json/kind. The corrected witness updates all
bound fixture fields and explicitly proves _command_document accepts the input
before testing the policy guard. It then passes normally and fails its mutant.

Fresh exact-head review, both CI events and a clean connector are required after
this follow-up. Prior green results on 65c9ab1 do not certify the new head.
