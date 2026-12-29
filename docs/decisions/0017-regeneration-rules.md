# 0017: What a re-run does with the manifest

- **Status:** Accepted (maintainer decisions in PR #12)
- **Date:** 2026-12-08
- **Phase:** 4
- **Extended by:** [ADR-0030](0030-changing-the-options-of-an-earlier-run.md) (runs of the same setup,
  shared values, marked entries that are gone); [ADR-0032](0032-removing-whats-no-longer-generated.md)
  (`prune`); [ADR-0034](0034-when-a-changed-statement-replaces-the-old-one.md) (changed statements);
  [ADR-0037](0037-comments-that-someone-added-to-a-definition.md) (comments in a definition);
  [ADR-0038](0038-updating-a-packages-operations-in-place.md) (packages' operations)

## Context

With the manifest ([ADR-0016](0016-manifest-format.md)), a re-run can compare three things
for every file and edit in the plan: what's **recorded**, what's **on disk** and the **new
output**. Design §9 had a four-row table; this completes it, and settles the flags, dry
runs, removals and the errors. Before Phase 4, a re-run that finds a file it wrote with
different content is a conflict even if the generator just improved, and an `InsertInto`
statement edited by hand is inserted a second time.

## Decision

### Generated files (`CreateFile`, `Render`)

| # | Recorded? On disk | New output | Default | Flag |
|---|---|---|---|---|
| F1 | No; absent | any | Create it, record it | |
| F2 | No; present, same content | same | Record it (adopt) | |
| F3 | No; present, different | differs | **Conflict**, exit `3` | `--overwrite` |
| F4 | Yes; as recorded | same | Nothing; add this run to `runs` | |
| F5 | Yes; as recorded | differs | **Update it** and set `runs` to just this run, if every run in `runs` is this generator's (warning with the runs it replaced); otherwise **conflict**, exit `3` | `--overwrite` |
| F6 | Yes; changed by hand | same as disk | Record the new hash | |
| F7 | Yes; changed by hand | differs | **Hand edit**, exit `3` | `--overwrite`, `--keep` |
| F8 | Yes; deleted | any | **Skip**, warning once | `--restore` |

Writing new content (F3, F5 and F7, with `--overwrite` where needed) sets `runs` to just
this run: `runs` lists the runs that wrote the content on disk, and the others wrote the
old content. Runs can share the file again through F4 when their output is identical.

When F5 replaces other runs of the same generator, it names them (added in Phase 4
(2/3), as asked in PR #12, and corrected in its review), so runs that disagree about a
shared file's content don't rewrite it in turn silently. It doesn't tell the user to
re-run them: whether the old content mattered is for the user to judge.

```
Warning: updated app/routes/__init__.py, last written by route --name users.
```

A file skipped as deleted by hand (F8) skips the plan's edits to it as well, without a
second warning.

### Edits (`AddImport`, `InsertInto`, `AppendToList`, and ops from packages)

| # | Recorded? | In the file now | Default | Flag |
|---|---|---|---|---|
| E1 | No | not there | Apply it, record it | |
| E2 | No | already there | Record it (adopt) | |
| E3 | No, and a different definition of the name is there | — | **Conflict**, exit `3` | `--overwrite` |
| E4 | Yes | as recorded | Nothing; for a definition whose new code differs, **update it** | |
| E5 | Yes (a definition) | changed by hand | Same as the new code: record it. Otherwise **hand edit**, exit `3` | `--overwrite`, `--keep` |
| E6 | Yes | removed | **Skip**, warning once | `--restore` |

"There" means applying the op changes nothing, so the rows work for ops from packages too.
For a definition, "changed by hand" is "the name is there, but the code differs from the
recorded code" and "removed" is "the name is gone". For any other edit joinwright can't
tell an edited statement from a removed one, so a statement that isn't there is
*removed by hand*.

This narrows [ADR-0015](0015-anchors-and-code-ops.md): a different definition of an
existing name stays a conflict only when no record says this run inserted it.

How the engine tells these apart (Phase 4 (3/4)): it applies the *recorded* op to the
file. No change means the edit is there as recorded; a `ConflictError` means a definition
of that name is there but differs (changed by hand); any other change, or an anchor that
no longer matches, means it was removed. Two optional `EditBackend` methods help match a
new op with its record: `identity(op)` names what identifies it across changes to its
code (the Python backend: `"function 'health'"` for an `InsertInto` of one definition),
and `equivalent(a, b)` matches code laid out differently. Updating a definition in place
uses `InsertInto(..., replace=True)`.

Edits to a file the run writes itself (F1, F3, F5, F7 with `--overwrite`, F8 with
`--restore`) are applied as new: the file is joinwright's output, so a missing edit there
wasn't removed by hand. Edits to a file skipped as deleted are skipped with it.

**`--keep` and edits to a kept file** (decided in Phase 4 (3/4), as #13's review asked):
edits still apply to a file kept as changed by hand. Edits are made for files people
write, and skipping them would leave, say, a route rendered but not registered. So the
warning doesn't claim the file was left alone: `kept your changes to
app/routes/invoices.py instead of writing joinwright's new version.` An edit kept with
`--keep` (E5) is a definition left as the user changed it.

### Removals: warn once, then mark

Deleting a generated file or line is a choice the user already made, so a re-run doesn't
put it back, and doesn't repeat the warning forever:

- The first **real** run that finds a recorded file deleted (F8) or an edit removed (E6)
  warns and marks the entry `removed = true`. Later runs skip it quietly. Dry runs don't
  write, so they keep warning until a real run marks it.
- A run that only marks a removal changes no project file, but it updates the manifest, so
  its summary says "Updated .joinwright/manifest.toml."
- The mark is shared through the committed manifest: teammates don't see the warning
  again, and the removal shows in `status` and in the manifest's diff.
- **The mark never disagrees with the disk.** If the file or line is put back by hand so it
  matches again, the next real run clears the mark and the entry is handled as if it had
  never been removed (F4–F7, E4–E5). `--restore` puts it back and clears the mark.

A changed file (F7) isn't marked: it's a difference nobody resolved yet, so it stops every
run until `--overwrite` or a manual fix.

### Entries a run no longer produces

A run's plan doesn't cover other runs' entries, so records are never removed
automatically. When a run finds an entry with **its own run key** that its plan no longer
produces (after a generator upgrade), it warns once and marks it `stale = true`, the same
way as removals:

```
Warning: app/main.py: app.include_router(invoices.router) is no longer generated by route --name invoices, but it's still in the file; remove it if the new code replaces it.
```

The warning says whether the edit is still in the file as recorded (after this run's
edits): joinwright doesn't remove it, and the new statement was added next to it
(ADR-0015 can't update a statement in place), so the user should know to remove it.
When it's already gone, the warning ends after the run. In every edit warning, a
definition is named by its backend's `identity` (`function 'health'`), other edits by
the first line of their code (Phase 4 (3/4), from #14's review).

A file with several runs just drops this run from `runs`; only its last run warns. If a
later run produces the entry again, the mark is cleared. Removing the stale code and its
record waits for the delete ops on the roadmap.

### Hand edits and conflicts stop the whole run

- One hand edit or conflict stops the run before anything is written, as a failed op does
  today. The error lists every hand edit and conflict in the run at once, then
  "Nothing was written.", then a hint.
- Hand edits raise a new **`HandEditError`**, a subclass of `ConflictError`, so the CLI's
  exit code is `3`, as for conflicts.
- **Reformatting is recognized.** When a generated file that has an edit backend was only
  reformatted (F7, but the file on disk and the new output are *equivalent*), the error
  says so and suggests configuring `[tool.joinwright.format]`; it still stops the run.
  `EditBackend` gains an optional `equivalent(a, b) -> bool`; the Python backend compares
  `ast.dump` and the comments from `tokenize` (`ast` drops comments). Without the method,
  the plain message is shown. The manifest has only a hash, so the comparison is with the
  new output: it catches `ruff format .` after an unchanged generator, and falls back to the
  plain message if the generator changed as well. Once the formatter is configured, the
  new output matches the file and F6 records it.
- Edits don't need this: definitions are compared by syntax tree already.

### Flags

- `--overwrite`: replace hand edits and conflicts with the new output (F3, F5, F7, E3,
  E5). `--keep`: leave hand-edited files and definitions as they are and write the rest
  (F7, E5). Together they're a usage error (exit `2`). `--restore` puts back removed files
  and edits (F8, E6) and combines with either.
- Each applies to every matching file and edit in the run. Per-path forms
  (`--overwrite app/main.py`) can come later without breaking these.
- **After `--keep`, the old record stays**, so the entry still shows as *changed by hand*
  and the next run stops again. Recording the user's version would let the next run
  overwrite it silently. A 3-way merge (roadmap) is the fix for "keep my edit and take the
  update".

### Dry runs and the diff

- A dry run stops like a real run (exit `3`, same message). `--dry-run --overwrite` shows
  what would replace the hand edits.
- The manifest isn't in `Result.changes` or the diff: it's bookkeeping, and its hashes would
  make every diff noisier. The summary says when it was (or would be) updated. Applying a
  dry-run patch by hand still works: the next real run adopts the files and edits (F2, E2).
- Adopting reports a count:
  "Nothing to change; the project is already up to date. Recorded 4 existing files and
  edits in .joinwright/manifest.toml."

## Alternatives considered

- **Treat removals as hand edits** (stop every run). Never silent, but every later run then
  needs `--keep`.
- **Warn about removals on every run.** Trains people to ignore warnings.
- **Write everything else and report what a hand edit blocked.** Partial results are harder
  to reason about, and `--keep` gives that on request.
- **One `--on-hand-edit=stop|keep|overwrite` option.** Easier to extend, but the hints
  read better with words a user types directly. The Python API uses that form
  ([ADR-0018](0018-status-and-python-api.md)).
- **Put the manifest in the diff.** Then a dry-run patch is the complete change, but every
  diff carries hashes nobody reviews.
- **Hash the syntax tree** instead of recognizing reformatting in the error
  ([ADR-0016](0016-manifest-format.md)).

## Consequences

- Phase 4 (2/3) implements F1–F8, the flags, the marks, `HandEditError`, the reformatting
  message and `EditBackend.equivalent`; (3/3) implements E1–E6 and the stale-entry
  warnings for edits.
- A generator upgrade that changes a non-definition edit leaves the old one in the file
  with a warning until delete ops exist.
- The engine reads every file a plan touches before deciding, as it already does for edits.
