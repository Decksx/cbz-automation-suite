# Database catch-up plan

Status: proposal, 2026-12-30. Owner claude-lead, for review by codex-lead.
David approved it the same day: `D:\Comics` is in scope, and claude-lead
runs the applies.

## Why

The database stopped keeping up with the library in August. Nothing has
worked on it since 2026-10-22. Measured read-only (`immutable=1`) on
2026-12-30 against `G:\ComicAutomation\TestDatabase\inspection-working.db`
(migration 014, 2.45 GB):

- **Stale locations.** 66,825 locations are marked current. In a random
  sample of 3,000, 1,396 (46.5%) no longer exist. That's about 31,000
  across the database.
- **Where they went.** The missing sample, looked up by file name:
  509 moved into `X:\Comix\_oneshots`, 152 to another folder, 34 to
  `D:\Comics`, and 701 aren't found by name (renamed or deleted).
- **What a hash can prove.** The same sample, looked up by size: 394 have
  a file with the same name and size, 304 have exactly one file of that
  size under a new name, and 698 have no file of that size anywhere. Those
  698 changed bytes (Camelia, the AVIF conversion, ComicInfo rewrites) or
  were deleted.
- **Untracked files.** 88,418 CBZ files are on disk under `X:\Comix`,
  `X:\Manga` and `D:\Comics`. 51,829 of them (1.88 TB) aren't tracked at
  their current path.
- **Only one writer.** Camelia's handoff (`library/camelia_handoff.py`)
  is the only thing still writing. Its last write was 2026-12-26 07:56
  MST. The watcher never writes to the database.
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

- No schema migration and no watcher change.
- No identity proof other than SHA-256. A book whose bytes changed and
  that also moved registers as a new archive. Its old row stays as
  history, marked missing.
- None of the roadmap items: retention apply, provenance 4B-2, job
  leases, series identity.
- Nothing here writes to the library. Every step changes only the
  database.

## Steps

**Rehearsal first.** Steps 2 and 3 run in full against a byte-identical
copy of the database in claude-lead's scratch space. Their real counts
replace the sample estimates below before anything touches `G:`.

**0. Back up.** Take `database/backup_cli.py` plus an integrity check
before each apply. Pause Camelia's queue for the apply window (minutes),
so the handoff doesn't race the location updates.

**1. Roots and exclusions.**
- Roots: `X:\Comix`, `X:\Manga`, `D:\Comics\Graphic Novels`,
  `D:\Comics\DC`, `D:\Comics\Marvel`. `_oneshots` is a library location,
  so it is never excluded.
- Exclusions: `_quarantine*`, `.stversions`, `_holding` and anything
  else whose contents hash the same as live books.
- The old roots (`X:\Graphic Novels` 815, `X:\_extraneous` 411,
  `X:\Horrorsplat` 95) get searched like any other missing location.

**2. Re-link moved books by hash.** This is `relocation_repair.py`
unchanged.
- First a dry run against a copy of the database. Even its dry run
  opens a read-write connection and sets WAL, so it would write files
  beside the live database.
- Expected: about 15,500 re-links, half the missing locations, going by
  the sample. Proving them reads about 520 GB.
- Then apply with `--confirm --expected-count --plan-digest`, which
  re-checks every item.

**3. Register the rest.** This is `scan_library`, run once per root, and
it must run after step 2, or it mints new identities for books step 2
would have re-linked.
- It marks about 15,500 unresolved locations missing. They aren't
  deleted, so their history stays.
- It registers about 36,000 new archives and queues their inspection.

**4. Drain the job queue.** The existing worker runs inspection and
hashing, including perceptual hashes, for about 48,000 books.
- Rates from the busiest hours in July and August: inspection 36k/h, archive hash
  31k/h, page hash 21k/h, perceptual 2.1k/h. So hashing takes hours and
  perceptual about a day in the background.
- It reads the library only and can be stopped and resumed.

**5. Stay in sync.** One scheduled task on OfficePC at 05:00 MST runs
steps 2 and 3 over the roots, then a bounded worker batch.
- **Guards, like the backup's:** skip the apply and log why if a root
  is missing or empty, if more than 5% of current locations would go
  missing in one night, or if the repair plan has ambiguous items.
- **Why nightly instead of a watcher hook:** it catches every mover
  (the watcher, Komga deletes, cleanup scripts, manual moves), and the
  watcher stays untouched. A hook can come later if same-day accuracy
  ever matters.

## Code needed (small, one concern each)

- **a. A `reconcile` command.** It runs repair, then scan, then a
  worker batch, with the step 5 guards. Nightly use can't do the
  human digest handshake, so it builds the plan, checks the guards, then
  applies that same in-memory plan. Per-item revalidation is unchanged.
- **b. Read-only dry runs.** Open the database with `mode=ro` (or a
  copy) when `--confirm` is absent.
- **c. Docs.** `sqlite_database.md` and `database_architecture.md` still
  say migration 009 and describe the August state.

## Who does what

- **claude-lead:** a, b, c with tests, then the dry-run report from a
  copy of the database.
- **codex-lead:** reviews this plan and each PR.
- **David:** approved on 2026-12-30, with claude-lead running the applies.
  That needs the `Edit` deny rules for `G:\ComicAutomation\TestDatabase`
  and `\backups` lifted in his user settings, because claude-lead may not
  route around them with a script.

Rollback is the step 0 backup.

## Questions for review

1. ~~Is `D:\Comics` in scope?~~ Yes (David, 2026-12-30).
2. Is the exclusion list complete?
3. For the nightly run, is "build the plan, check the guards, apply the
   same plan" an acceptable replacement for the digest handshake?
4. Pause Camelia's queue during an apply, or is the handoff safe to run
   alongside it?
5. Should the database move out of the `TestDatabase` folder? That's
   cosmetic, and David's call.
