# Library tag search, bulk move and quarantine

Find every book with a given ComicInfo tag, then move or quarantine all of
them in one reviewed, journalled, undoable run.

## 1. Build or refresh the tag index

```
python -m comic_automation.library.tag_index --database "<state dir>\library\tag_index.sqlite3" update --root "X:\Comix" --root "X:\Manga"
```

- It only reads the library. The index is its own SQLite file, a cache that
  can be deleted and rebuilt at any time.
- The first build of about 79,000 books took 8.5 minutes (2026-12-22). Later
  runs re-read only new or changed books.
- The console's **Library tags** card shows the exact command for the
  configured libraries, and when the last scan finished.
- The index can lag the library. Everything below re-checks each file
  itself.

## 2. Search

Use the **Library tags** card in the console, or the command line:
`... tag_index --database DB search --tag "AI Generated" --match contains`.

- Several tags must all match (AND).
- **Exact** compares whole tags, ignoring case and spacing.
- **Contains** matches inside a tag, so "ai generated" also finds
  "Other: AI Generated".

## 3. Plan

The card's **Plan a move or quarantine** box writes this command for the
current search:

```
python -m comic_automation.library.tag_bulk plan --index DB --tag T [--match contains] [--field tags|genre] [--root R]
    --action quarantine|move --destination D (--mirror-root "F:\comics-backup" | --no-mirror) --out PLAN.json
```

- It reads only. It never overwrites an existing plan file.
- **quarantine** moves each book to `D\<library name>\<path below the library>`.
  New comic quarantines go on F: (`F:\_quarantine\tag-<tags>-<date>`) and are
  purged after 30 days.
- **move** renames each book to the same relative path under another library
  root. Moves within one drive only.
- **Skipped books** are listed in the plan with a reason, and are not planned:
  - gone from disk;
  - a different size than the index recorded;
  - the destination is already taken;
  - (for a move) already in the destination library.
- **Backup mirror.** The nightly backup mirrors each library to
  `F:\comics-backup\<library name>`. With `--mirror-root`, each book's backup
  copy moves too:
  - for a quarantine, to `D\_backup-mirror\...`;
  - for a move, to the new path in the mirror.

  Without this, the next backup run sees a mass deletion and stops on its
  "over 10% to holding" guard. You must choose either `--mirror-root` or
  `--no-mirror`.

The plan command prints the plan's digest and book count, and the apply
command to run next.

## 4. Apply

```
python -m comic_automation.library.tag_bulk apply --plan PLAN.json --expect-digest <digest> --expect-count <n> --attest-quiescent
```

- **It refuses to run** unless all of these hold:
  - the digest and count match the plan file;
  - the plan wasn't edited after it was made;
  - the operator attests that the watcher and Camelia are stopped.
- **Every book is re-checked** just before it moves, by size and modification
  time. A changed book is skipped, not moved. Nothing is ever overwritten.
- **Across drives** (X: to F:), a move copies to `<target>.partial`, flushes it,
  and compares SHA-256 of both copies. Only then does it rename the copy into
  place and remove the original. On the same drive, it's a single rename.
- **Journal.** Each step is appended to `PLAN.json.journal.jsonl`, and
  fsynced, before the next step starts. The journal records:
  - `intent` and `moved` for the book;
  - `mirror_intent` and `mirror_moved` (or `mirror_missing`) for the backup
    copy;
  - `skipped`, with a reason.
- **Rerunning** the same apply command after a crash resumes it:
  - finished books are counted as already done;
  - a step that was interrupted after its intent is completed. If a
    cross-drive copy is in place and both copies hash the same, the leftover
    original is removed.
- **Emptied folders.** Folders left with no books (they may still hold
  `series.json` or covers) are listed in the summary, not deleted.

## 5. Undo

```
python -m comic_automation.library.tag_bulk undo --plan PLAN.json --attest-quiescent
```

- It moves every book and backup copy the journal records as moved back to
  where it came from, newest first.
- It never overwrites. If a book's original path has been taken since, that
  book is recorded as `restore_skipped`.

## Not covered yet

- Editing the tags themselves inside the CBZ.
- Applying a plan from the browser. The console stays read-only for library
  writes until the watcher state can be confirmed (M6).
- The library writer gate. No writer takes it yet, so apply relies on the
  quiescence attestation, as `canonical_apply` does on unenforced roots.
