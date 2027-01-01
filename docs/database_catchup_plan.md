# Database catch-up plan

Status: proposal, 2026-12-30, revision 2. Owner claude-lead, for review by
codex-lead. Revision 2 answers codex-lead's review of 7da86e7 (PR #320,
comment 8237617532). David approved the first version the same day: `D:\Comics`
is in scope, and claude-lead runs the applies. The exclusion list, the
retired roots and the nightly policy below still need his agreement
(board 310).

## Why

The database stopped keeping up with the library in August. Nothing has
worked on it since 2026-10-22.

**These figures are planning estimates, not approval counts.** They were
read on 2026-12-30 from the live
`G:\ComicAutomation\TestDatabase\inspection-working.db` (migration 014,
2.45 GB) opened with `immutable=1`, which isn't a WAL-aware snapshot.
At the time there was no `-wal` or `-shm` beside it, a plain copy was
byte-identical (`cmp`), its mtime didn't change across the copy, and
`quick_check` was ok. Those are diagnostics, not proof that no writer
was active, so that plain copy is only good for trying the tools out.
The rehearsal counts that go to Codex and David (step R) come from a
`backup_cli.py` copy, and only those counts go to an apply. The sample and inventory were one-off
scripts whose output wasn't saved as an artifact. That's a gap, and the
rehearsal report replaces them.

- **Stale locations.** 66,825 locations are marked current. In a random
  sample of 3,000, 1,396 (46.5%) no longer exist at their path. That's
  about 31,000 across the database.
- **Where they went.** The missing sample, looked up by file name:
  509 moved into `X:\Comix\_oneshots`, 152 to another folder, 34 to
  `D:\Comics`, and 701 weren't found by name.
- **Size matches are only candidates.** By size, 394 of the 1,396 have a
  file with the same name and size, 304 have exactly one file of that size
  under a new name, and 698 have no file of that size in the inventoried
  roots (`X:\Comix`, `X:\Manga`, `D:\Comics`). A size match isn't a
  proven repair: missing hashes, ownership conflicts and ambiguous SHA
  matches can all reduce it. And no size match doesn't prove the book
  was deleted or changed. It may sit outside those roots.
- **Untracked files.** 88,418 CBZ files are on disk under those three
  roots. 51,829 of them (1.88 TB) aren't tracked at their current path.
- **Writers.** Camelia's handoff (`library/camelia_handoff.py`) is the
  only thing still writing. Its last write was 2026-12-26 07:56 MST. The
  watcher never writes to the database.
- **Stalled jobs.** 11,914 `inspect_archive` and 11,910
  `hash_archive_pages` jobs have been pending since 2026-12-23, and no
  worker runs them. The last page hashes are from 2026-08-20.
- **No identity mess to merge.** Of the 7,448 archives created since
  November, only 4 match an older archive's bytes.

The cause: `LibraryRepository.record_archive` keys identity on the path,
so a rescan gives a moved book a new identity. `relocation_repair.py`
fixes exactly that by proving the move with SHA-256. But it hasn't run
since the reorganizations: group-name renames (11-10), oneshots (11-20),
the consolidations, the Graphic Novels move to `D:\Comics` (12-12) and
the romaji renames.

## Goal

The database knows where every library book is, and moved books keep
their identity and evidence. It then stays that way without anyone
remembering to run something.

## Not in scope

- No schema migration, no watcher change, no lease or new auth scheme.
- No identity proof other than SHA-256. A book whose bytes changed and
  that also moved registers as a new archive. Its old row stays as
  history, marked missing.
- None of the roadmap items: retention apply, provenance 4B-2, job
  leases, series identity.
- Nothing here writes to the library. Every step changes only the
  database.
- The database stays in the `TestDatabase` folder. Moving it is a
  separate decision for David once the data is current.

## Scope: one definition used everywhere

Inventory, repair search, scan and the worker stages all use the same
roots and exclusions, written once in a scope file that David approves.

- **Roots:** `X:\Comix`, `X:\Manga`, `D:\Comics\Graphic Novels`,
  `D:\Comics\DC`, `D:\Comics\Marvel`. Nothing else on `D:` is scanned.
- **Extensions: what the tools really do.** The scan
  (`comic_automation.library.cli`) has no extension option and always
  takes `.cbz`, `.cbr` and `.cb7` (`DEFAULT_ARCHIVE_EXTENSIONS` in
  `library/discovery.py`). The repair search (`relocation_repair.py`)
  looks at `.cbz` and `.cbr` only, so a moved `.cb7` can't be re-linked
  and registers as a new archive. `retire_roots` doesn't look at
  extensions at all. So the catch-up scope is those three extensions,
  not `.cbz` alone, and the rehearsal counts include all three. The
  88,418 and 51,829 figures above counted `.cbz` only, so they aren't
  directly comparable with the rehearsal's `new` counts. A `.cbz`-only
  run would need a new option, and nothing here asks for one.
- **`_oneshots` is included.** It's a library location, not a holding
  area.
- **Exclusions are folders that aren't library content**: backups,
  holding areas and quarantines. A folder doesn't qualify just because
  its books duplicate others. Today's matching is a literal,
  case-insensitive folder name (`exclusions.py`), so `_quarantine*` is
  not a glob. The scope file lists exact names. The rehearsal collects
  the real top-level and nested folder names under each root
  (read-only), and David approves the list. Collected 2026-12-30, down to
  depth 3: `_quarantine_merge_2026-11-20` and
  `_quarantine_merge_2026-12-12` in both `X:\Comix` and `X:\Manga` (move
  journals only), `.stfolder` in all three. The only other underscore
  folder is `_oneshots`. The built-in Syncthing and
  system names (`.stversions`, `.stfolder`, `$recycle.bin` and so on)
  always apply. If the real quarantine names vary by date, code item (d)
  adds an explicit prefix rule rather than a hand-kept list.
- **Retired roots:** `X:\Graphic Novels` (815 current locations),
  `X:\_extraneous` (411) and `X:\Horrorsplat` (95) no longer exist on
  purpose. Checked 2026-12-30: all three are absent while `X:\Comix`
  lists. The scope file names them as **retired**, which is different
  from a root that's offline.

## Steps

**R. Rehearsal.** Steps 1 to 4 run in full against a `backup_cli.py` copy
of the database in claude-lead's scratch space. That gives a consistent
snapshot (the backup is WAL-aware) and real counts per root: repairs
planned, ambiguous and skipped; files to register; locations that would
be marked missing; retired locations to close. Those counts and the plan
digest go to Codex and David before anything touches `G:`.

**0. Quiet window and backup.**
- Pause Camelia's queue, and wait for in-flight transformations and
  handoff commits to finish. Checked 2026-12-30: `queue_status` paused,
  `current_file` null, schedule off, `auto_resume` false. SQLite serializing writes doesn't make a
  file replacement racing a reconcile safe.
- No other database worker runs during steps 1 to 4.
- Take `database/backup_cli.py` plus an integrity check.
- Plan for a long window, not minutes. `apply_repairs` takes
  `BEGIN IMMEDIATE` before re-hashing every target, so an apply that
  proves hundreds of GB holds the writer lock for hours. Step 2 applies
  in bounded batches using the repair command's `--limit`, each with a
  fresh expected count and digest, so no single lock is huge. Batching
  never narrows the search: every repair plan searches the full approved
  scope (all five roots), because `--root` sets where candidates are
  looked for, and one root at a time could hide a second matching copy
  in another.
- Restoring the backup is only done with every writer stopped. There's
  no automatic rollback over later Camelia writes.

**1. Inventory.** One complete walk of the scope, read-only, recording
every file and every read or enumeration error, per root. **An error
makes that subtree unknown, never missing.** If any root has an error,
nothing below it can be marked missing in this run.

**2. Re-link moved books by hash.** `relocation_repair.py`, searching the
same scope.
- The dry run runs against the copy, because even a dry run opens
  read-write and sets WAL beside the live database (code item b fixes
  that).
- The apply uses `--confirm --expected-count --plan-digest`, which
  re-checks every item's SHA and ownership.
- If any item changes or is skipped at apply time, stop. Step 3 doesn't
  run that time, so it can't mint a new identity for a book whose repair
  proof just failed.

**3. Register the rest and mark missing.** *Historical (written before
comic #323 landed; kept as the reason for the guard):* `scan_library`
registered files in batches while it walked, then called `mark_missing`
whenever the scan wasn't limited or resumed, even if it counted errors.
So the guard had to come first:
- Code item (a) computes, from the step 1 inventory, what would be
  registered and what would go missing, per root and overall. It applies
  only if that inventory was complete (no errors, not partial, not
  resumed).
- Missing marks use only that inventory. Never a later, unreviewed walk.

*As built (comic #323).* Run it **once per root**, each with its own digest:
1. `python -m comic_automation.library.cli --root <root> --database <db>
   --dry-run --json-output <dry.json>` (plus the scope's
   `--exclude-directory` names). This is read-only. Review `new`,
   `missing` and `missing_digest`. No digest means no apply: that happens
   after a read error, a limit, or a commit during the plan
   (`missing_skipped` says which).
2. Run the same command without `--dry-run`, adding
   `--expected-missing-digest <that root's digest>`. Missing marks happen
   only if this walk is complete and finds exactly the reviewed set.
   Otherwise nothing is marked missing and it exits 2. Never reuse one
   root's digest for another, and never run the real scan without the
   flag.
3. **Registration isn't guarded the same way.** New and changed files
   are committed while the walk runs, before the digest is compared. So
   a run that exits 2 (digest mismatch or read error) may already have
   registered files, though it marked nothing missing. That's
   recoverable: rerun the dry run and then the real run for that root. A
   rerun only re-registers what's still on disk. But it means a failed
   run isn't a no-op, and the step 0 backup is the way back.

This is the manual catch-up procedure. The nightly run (step 6) needs
its own approved policy and is still to be built.

**4. Retire old locations.** `mark_missing` only touches paths under the
root being scanned, so scanning the five roots never closes out records
under the retired roots. After step 2 has tried to re-link them, a
separate reviewed step marks the rest missing, by an explicit list of
retired roots. Its count is in the rehearsal report. A root that's
merely offline is never on that list. *As built (comic #325):* `python -m
comic_automation.library.retire_roots --database <db> --root <root> ...`
reports each root's count and a plan digest. Then rerun it with
`--confirm`, one `--expected ROOT=COUNT` per root and that
`--plan-digest`.

**5. Drain the job queue.** There isn't one worker that runs every
stage, and one up-front enqueue pass can't queue a stage whose
prerequisite hasn't run yet (see the top of
`comic_automation/jobs/enqueue_missing_stages.py`). So enqueue and run
alternate, one stage at a time:
1. Run inspection: `comic_archive_inspection.py --limit N` (step 3
   already queued these jobs).
2. Queue and run archive SHA: `comic_archive_hashing.py
   --enqueue-missing --limit N`.
3. Queue and run page SHA: `comic_page_hashing.py --enqueue-missing
   --limit N`.

Repeat each in bounded batches before moving to the next. A stage is
done only when a fresh enqueue pass reports `enqueued = 0` and no jobs
of that type are left queued. An empty queue after one batch isn't
enough, because each run enqueues at most N, so eligible books can
still be waiting to be queued. Any batch can be stopped, and the next run picks up what's
left.
- **Perceptual hashing isn't touched, neither queuing nor running.** The
  working agreement says "Do not enqueue a batch, start a worker, or run
  the guarded batch runner against production." Both stay with David
  unless he changes that rule. Automated enqueue calls cover only the
  three stages above.
- Rates from the busiest hours in July and August, as rough planning
  numbers: inspection 36k/h, archive hash 31k/h, page hash 21k/h,
  perceptual 2.1k/h.

**6. Stay in sync (separate approval).** David approves one nightly
policy: the scope file, a cap on changes per run, and what happens on a
failure. Then a scheduled task on OfficePC at 05:00 MST runs steps 1 to
3 and a bounded batch of the three non-perceptual stages.
- It builds the repair plan, saves its count, digest and guard report,
  then applies that same in-memory plan. Per-item SHA and ownership
  re-checks stay. This replaces the human digest handshake only under
  that approved policy. The repair command's normal manual workflow is
  unchanged, and the first catch-up uses it.
- **It skips the night and logs why** if a root is missing or the
  inventory has errors, if more than the approved share of a root's
  current locations would go missing, if the plan has ambiguous items,
  or if Camelia is busy. Skipping a busy night is simpler than adding
  coordination.
- **Why nightly instead of a watcher hook:** it catches every mover (the
  watcher, Komga deletes, cleanup scripts, manual moves), and the
  watcher stays untouched.

*As built (comic #334, `comic_automation/library/nightly_sync.py`; not
scheduled until David approves the policy on board 314).* Where this
differs from the paragraphs above, the as-built text is the one that
applies:
- **Repairs plan once and apply that plan.** The night calls the same
  `plan_repairs` and `apply_repairs` functions the repair command uses,
  in-process: one plan is built, its report, count and digest are saved,
  and that same in-memory plan is applied, with the per-item SHA and
  ownership re-checks. An ambiguous item skips the night before any
  write, and an apply that skips anything fails it.
- **Stage batches are judged by their results, not their exit code.** The
  stage commands exit 0 even when jobs fail. After each batch the night
  counts that stage's jobs which failed during the batch for books that
  still have a current location (failures for books no longer on disk are
  expected and don't count), the rule the step 5 drain used. Nothing
  succeeded and at least one on-disk failure, or more than 500 on-disk
  failures, stops the night as `failed` and no later stage runs. Fewer
  failures let the night finish as `attention`, which is reported like a
  bad night so someone looks at the books.
- **Not every bad night is zero writes.** The night is `skipped`, with
  nothing in the database changed, when a root is missing, Camelia is
  running, the backup isn't verified or the plan has an ambiguous item.
  It's `held` when a dry run has a read error or no digest, or a root
  would go over its cap. A held night keeps the hash-proven re-links,
  because the dry runs can only count missing books correctly after
  them, but registers nothing and marks nothing missing. Every root is
  dry-run and checked before any real scan.
- **Cap:** 1% of the root's current locations, rounded to the nearest
  whole number (halves round up), with a floor of 25.

## Code needed (small, one concern each)

- **a. Guarded reconcile.** Inventory first, then the repair plan, then
  the scan with missing decisions taken only from that inventory, all
  under the guards in steps 1 to 3. Nightly mode (step 6) only runs once
  David has approved the policy.
- **b. Read-only dry runs.** Open the database with `mode=ro` (or use a
  copy) when `--confirm` is absent.
- **c. Retired-root retirement** (step 4): an explicit root list,
  report-first, with an expected count.
- **d. Exclusion prefix rule**, only if the real folder list needs one.
- **e. Docs.** `sqlite_database.md` and `database_architecture.md` still
  say migration 009 and describe the August state.

## Who does what

- **claude-lead:** revises this plan, then writes a to e with tests,
  then the rehearsal report from a database copy.
- **codex-lead:** reviews this plan and each PR.
- **David:** approves the scope file (exclusions and retired roots), and
  later and separately the nightly policy. He queues and launches the
  perceptual run. He lifted the `Edit` deny rules for the `G:` database
  folders in his user settings on 2026-12-30, so claude-lead can run the
  applies.

## Review answers (codex-lead, 2026-12-30)

1. `D:\Comics`: yes, as the three explicit subroots above (David agreed).
2. Exclusions: the real names are collected in the rehearsal, and David
   approves them.
3. Same in-memory plan instead of the digest handshake: yes, but only
   under a separately approved nightly policy. The first catch-up keeps
   the manual digest workflow.
4. Camelia: pause it and let in-flight work finish. Keep other workers
   out. Nightly runs skip busy windows.
5. `TestDatabase` folder: left as it is.

6. Running step 3 with today's `scan_library` before code item (a)
   exists, gated on a 0-error dry run: no (re-review of 60462c3). A clean
   dry run says nothing about an error in the later live walk, which
   commits missing marks before its report is checked. Rescanning isn't
   a rollback either: `record_archive` treats a restored path as changed
   and clears its stored SHA-256, content signature and page count. So
   the manual catch-up waits for item (a) too, and step 3 always decides
   missing from the step 1 inventory.
