# SQLite Database Foundation

## Status

The migration-driven SQLite operational core is implemented through
migration 014 and is in production use for:

- library discovery and checkpoints;
- archive identity and location history;
- archive inspection;
- persistent jobs and failure classification;
- archive-level SHA-256;
- exact page inventory and SHA-256;
- Version 1 dHash/pHash and decoded dimensions;
- review-only near-duplicate candidates;
- guarded quarantine history;
- at most one active job per stage and archive, and job cancellation;
- archive retirement and supersession, with disposition history;
- immutable archive revisions and their observations.

The current production metrics and next architecture work are tracked
in `docs/implementation_roadmap.md`.

## Authoritative files

```text
comic_automation/database/connection.py
comic_automation/database/migrations.py
comic_automation/database/migrations/*.sql
comic_automation/jobs/
comic_automation/library/
comic_automation/archive/
```

The original `scripts/db.py` and `scripts/db_cli.py` foundation remains
for compatibility, but the `comic_automation` package and numbered
migrations are authoritative for the production schema.

## Current migrations

```text
001 operational_foundation
002 discovery_checkpoints
003 archive_inspections
004 refine_inspection_status
005 job_failure_categories
006 archive_hashes
007 archive_page_hashes
008 near_duplicate_candidates
009 archive_quarantine
010 unique_active_jobs
011 job_cancellation
012 archive_retirement
013 archive_supersession
014 archive_revisions
```

See `docs/database_architecture.md` for the table-level summary.

## Connection settings

Writable package connections enable:

```text
foreign_keys=ON
journal_mode=WAL
synchronous=NORMAL
busy_timeout=30000
```

The package uses explicit transaction control (`isolation_level=None`)
so repository and queue code owns `BEGIN IMMEDIATE`, `COMMIT`, and
`ROLLBACK` boundaries.

The active database belongs on the Office PC. Do not open it for direct
writes over SMB. Future remote readers should use a read-only API or
verified snapshot.

## Migrations

`apply_migrations()`:

- discovers numbered `NNN_*.sql` files;
- skips already applied versions;
- applies each migration in one `BEGIN IMMEDIATE` transaction;
- records the version inside the same transaction;
- rolls back the whole migration on failure.

Production and maintenance commands may call migration application at
startup. A report with no new schema work returns an empty
`applied_migrations` list.

## Backups and integrity checks

Use SQLite's online backup API to create a consistent timestamped
backup. Guarded production work should:

1. verify the source with `PRAGMA quick_check`;
2. create a new backup without overwriting an existing file;
3. run `quick_check` against the backup;
4. record its path, size, and timestamp;
5. protect it from writes during the bounded operation;
6. verify its metadata remains unchanged afterward.

Do not treat a copied `.db` file as verified until SQLite opens and
checks it successfully.

`comic_automation/database/backup_cli.py` does steps 1 to 4. It also
checks that the source didn't change during the copy and that the
backup's schema and row counts match:

```text
python -m comic_automation.database.backup_cli --database <db> --backup <new file> [--json-output <report>]
```

Steps 5 and 6 are still the operator's job. The command returns once the
copy is verified. It doesn't protect the backup afterwards or re-check it
when the operation ends, so keep the backup read-only during the work,
and compare its size and fingerprint with the report afterwards.

## Current production database

The active backfill documented on 2026-07-29 uses:

```text
G:\ComicAutomation\TestDatabase\inspection-working.db
```

Although the directory retains the historical `TestDatabase` name, the
file is the operational working database for the guarded production
runs documented in `docs/development_log_2026-07-29.md`.

From late August to 2026-12-30 nothing but the Camelia handoff wrote to
it, so the catalog fell behind the library. Planning estimates from
2026-12-30, read with `immutable=1` (not a WAL-aware snapshot) and with
no saved sample artifact:

- In a random sample of 3,000 of the 66,825 current locations, 1,396
  (46.5%) no longer existed at their path. That's about 31,000 if the
  sample holds for the whole catalog.
- Of 88,418 CBZ files on disk under `X:\Comix`, `X:\Manga` and
  `D:\Comics`, 51,829 weren't tracked at their current path.

These aren't approval counts. The plan's rehearsal recollects them from a
`backup_cli.py` copy. `docs/database_catchup_plan.md` is the reviewed
plan for catching it up and keeping it in sync.

## Next database work

After the Version 1 perceptual-hash backfill and final coverage audit:

1. establish the minimum shared local DAL (in place:
   `comic_automation/database/dal.py`);
2. introduce immutable archive revisions and observations (in place:
   migration 014);
3. migrate derived evidence to revision-aware provenance;
4. add guarded revision retention/pruning;
5. harden jobs with leases, deterministic idempotency keys, and
   explicit retryability.

Do not introduce a network API, remote writer, or database-platform
migration until a measured operational requirement exists.
