# Library tag search, bulk move, quarantine and tag edits

Find every book with a given ComicInfo tag, then move or quarantine all of
them, or add, remove or rename a tag in all of them, in one reviewed,
journalled, undoable run.

## 1. Build or refresh the tag index

```
python -m comic_automation.library.tag_index --database "<state dir>\library\tag_index.sqlite3" update --root "X:\Comix" --root "X:\Manga"
```

- It only reads the library. The index is its own SQLite file, a cache that
  can be deleted and rebuilt at any time.
- The first build of about 79,000 books took 8.5 minutes (2026-12-22). Later
  runs re-read only new or changed books, and books that couldn't be read last
  time (a permissions fix changes neither a book's size nor its date).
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
python -m comic_automation.library.tag_bulk apply --plan PLAN.json --expect-digest <digest> --expect-count <n>
```

Stop the watcher and Camelia first: they move books too.

- **It refuses to run** unless the digest and count match the plan file and
  the plan wasn't edited after it was made.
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
python -m comic_automation.library.tag_bulk undo --plan PLAN.json
```

- It moves every book and backup copy the journal records as moved back to
  where it came from, newest first.
- It never overwrites. If a book's original path has been taken since, that
  book is recorded as `restore_skipped`.

## 6. Edit a tag in every match

Choose **Add a tag**, **Remove a tag** or **Rename a tag** in the card's plan
box. It writes this command for the current search:

```
python -m comic_automation.library.tag_edit plan --index DB [--tag T ...] [--match contains] [--search-field tags|genre] [--root R]
    (--add TAG | --remove TAG | --rename OLD NEW) [--field tags|genre] --out PLAN.json
```

- It reads only. It never overwrites an existing plan file.
- `--field` is the ComicInfo field to edit (Tags unless you pick Genre).
  `--search-field` limits the search, like `--field` does for `tag_bulk`.
- Without `--tag`, a remove or rename plans every book that has that tag.
  An add needs a search.
- Matching ignores case and spacing, as in search. A rename onto a tag the
  book already has leaves one copy, and a rename can fix a tag's spelling.
- An edited book's field is written back as one comma-separated list, with
  repeated tags dropped. The plan shows each book's old and new value.
- **Skipped books** are listed in the plan with a reason:
  - already as asked (the tag is already there, or already gone);
  - gone from disk, or changed since it was indexed (size or modification
    time);
  - its ComicInfo.xml can't be edited safely: more than one ComicInfo.xml,
    more than one top-level `<Tags>`, a `<Tags>` holding child elements,
    not UTF-8, or a DTD.
- **Backup note.** The nightly backup stops when more than 10% of a library
  would go to its holding folder, and every edited book counts. When a plan
  edits more than 10% of a library, it says so. After checking the edit, run
  the backup once with `-Force`.

Then apply it, with the watcher and Camelia stopped:

```
python -m comic_automation.library.tag_edit apply --plan PLAN.json --expect-digest <digest> --expect-count <n>
```

- **It refuses to run** unless the digest and count match the plan file and
  the plan wasn't edited after it was made.
- **Every book is re-checked** just before it changes: size, modification
  time and the ComicInfo.xml bytes must all match the plan. A changed book is
  skipped.
- **Only ComicInfo.xml changes.** Only the one field's element is rewritten.
  The rest of the XML, including spacing and a byte-order mark, stays as it
  was. Pages are copied into a new archive beside the book
  (`<name>.tagedit-partial`), never re-encoded.
- **Checked before the swap.** The new archive must list the same entries,
  sizes and CRC-32s as the book, and carry the planned ComicInfo. Only then
  is it flushed and renamed over the book in one step. Any failure leaves
  the book as it was.
- **Journal.** Each book's original ComicInfo.xml is written to
  `PLAN.json.journal.jsonl`, fsynced, before the book is replaced. Rerunning
  the same command after a crash resumes it. A book that was replaced but
  not yet recorded is recognised by its new ComicInfo, and isn't rewritten
  twice.
- **Tag index.** The edited books, and only those, are re-read into the
  index at the end.
- **Speed.** Each edited book is rewritten in full, at about the drive's
  copy speed. Expect roughly 8 to 10 minutes per 1,000 Comix books (46 MB
  each on average).
- No second copy of each original is kept. The nightly backup already keeps
  the previous version of every changed book in its 30-day holding folder,
  and the journal keeps every original ComicInfo.xml.

To undo:

```
python -m comic_automation.library.tag_edit undo --plan PLAN.json
```

- It writes each book's original ComicInfo.xml back, newest first, with the
  same checks as apply.
- A book changed again since the edit is recorded as `restore_skipped`, not
  overwritten.
- Once a plan has been undone, apply refuses it. To make the edit again,
  write a new plan.

## 7. Stage tag changes, then push them together

When you're making several tag changes, stage them first and push them in
one go. Each book is then rewritten once, however many changes name it.

**From the console:** search on the Library tags card, choose Add, Remove or
Rename under "Plan a change to every match", then click **Stage this
change**. Staged changes are listed under "Staged tag changes", each with
its book count and a Cancel button. **Push staged changes** starts the push
as a console job ("Push Staged Tag Changes"), which opens in the Jobs card.
The console refuses the push while the watcher is running or its state can't
be confirmed. The same tool is in the Tools card, where its Dry run box
(ticked to start) reports what a push would change.

From a terminal:

```
python -m comic_automation.library.tag_changes stage --changes CHANGES --index DB [--tag T ...] [--match contains]
    [--search-field tags|genre] [--root R] (--add TAG | --remove TAG | --rename OLD NEW) [--field tags|genre]
python -m comic_automation.library.tag_changes list --changes CHANGES
python -m comic_automation.library.tag_changes cancel --changes CHANGES --id N
python -m comic_automation.library.tag_changes push --changes CHANGES --index DB --plans-dir DIR [--dry-run]
python -m comic_automation.library.tag_changes undo --changes CHANGES --push N
```

- `CHANGES` is `tag_changes.sqlite3`, next to the tag index. It's its own
  file, so rebuilding or deleting the index never loses staged changes.
- **Staging changes no book.** It records the change and the books the
  search finds in the index now. A change staged after another one doesn't
  see books the first will retag: stage a rename, push, then search again.
- **Push** works out each book's final Tags and Genre from its ComicInfo.xml
  as it is then, applying the changes in the order they were staged. It
  writes one plan (`DIR\push-<id>-<time>.json`) and applies it exactly as
  `tag_edit apply` does: the same checks, journal and tag index update.
  `--dry-run` reports what would change and writes nothing.
- Changes are applied to each book's current tags, so a book that changed
  after staging still gets them.
- **A push that stops partway** resumes on the next push. A change can't be
  cancelled while a push is working on it. A push that stopped before its
  plan was written touched no book, so its changes go back in the queue and
  are pushed again. If the push's plan file has gone
  missing, the push is marked as needing attention and its changes aren't
  applied again, because some runs of changes aren't safe to repeat (remove
  B, then rename A to B). Check those books and stage the changes again.
- **Skipped books** (gone from disk, changed between planning and the
  rewrite, or a ComicInfo.xml that can't be edited) are counted in the push
  summary and not retried. Stage them again.
- **Undo** puts back the original ComicInfo.xml of every book one push
  edited, and marks its changes undone. A book that changed since the push
  is left alone. The push then stays pushed, its summary says how many books
  need attention, and another undo retries them.
- Stop the watcher and Camelia before a push or undo.

## Not covered yet

- Applying a move, quarantine or single tag-edit plan from the browser.
  Those still run from a terminal; staged tag changes push from the console.
- Undoing a push from the console. Use `tag_changes undo` from a terminal.
- The library writer gate. No writer takes it yet, so stopping Camelia
  before an apply, push or undo is up to you.
