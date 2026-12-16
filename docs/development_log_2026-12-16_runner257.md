# Descendant-grace fixture budget coupling — 2026-12-16

Addresses issue257 without changing production runner policy or claiming a
production outcome was falsely uncertain. The failing case is intended to
prove descendant grace starts at root exit regardless of pipe EOF. It used
SHORT, which ALSO shortens termination, pipe drain and writer cleanup, with a
0.3-second cleanup limit. Success could therefore fail for unrelated delayed
durable-log completion even when the descendant assertions all passed.

The case now shortens only descendant grace, retaining the existing production
bounds for the other phases. Its final assertion includes reason/log state,
budgets and ledger events so a different recurrence is not guessed at.
All other uses of SHORT and all runtime files remain unchanged.

Two deterministic tests block the real LogDisk.finish after proving native
root exit/job zero/reader EOF and a settled running commit. Only the injected
runner clock advances. A0.31-second cleanup may finish normally under production
policy, with a complete durable log/receipt. A5.01-second cleanup remains sticky
uncertain, emits no success receipt and retains the existing uncertainty proof.
No sleep is used to select the outcome; release/ready events fence the writer.

Validation: all45 runner-file cases passed/26.01s (43 existing,2 added).
Reintroducing DESCENDANT_GRACE=SHORT in memory makes the positive regression fail
deterministically with LOG_DRAIN_OR_CLEANUP_TIMEOUT (1 failed/2.01s), matching
the succeeded-versus-uncertain symptom. This proves the fixture coupling, but
the original CI failures did not retain owner.reason, so it does NOT establish
that every original failure had this cause. Issue257 stays open pending further
CI evidence rather than being auto-closed. No production timeout increase,
admission release shortcut, extra CI retry or terminal-state relaxation.

Only contained disposable fixture children, private ledgers, logs and receipts
were used; no watcher/library/deployment/detached/full local suite. Independent
exact-head review and both CI/connector gates still apply. Source parent is
#258 merge d2eb8c4; current native runner policy is unchanged.
