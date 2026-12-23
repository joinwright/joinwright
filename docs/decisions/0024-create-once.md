# 0024: `CreateOnce`: files that are only a starting point

- **Status:** Accepted (maintainer review of PR #20)
- **Date:** 2026-12-23
- **Phase:** 7

## Context

Some generated files are meant to be edited: a decision record, or the generator that
`new-generator` writes. The rules for re-runs ([ADR-0017](0017-regeneration-rules.md)) protect
output that stays joinwright's, and don't fit these files:

- Rendering the file again after someone filled it in is a hand edit (exit `3`), and `status`
  says "changed by hand" for good.
- Leaving the op out when the file exists gives a "no longer generated" warning on the second
  run.

So an author has no way to write such a generator well.

## Decision

`CreateOnce(op)`, exported from `joinwright.ops`, wraps the `CreateFile` or `Render` that
creates the file:

```python
ops.CreateOnce(ops.Render("adr.md.j2", path, title=opts.title))
```

- **If the file doesn't exist, it's created** (and formatted), as the wrapped op would.
- **If it exists, it's left alone**, whatever is in it, even if it isn't UTF-8 text: no
  conflict, hand edit or warning. The template isn't rendered. A directory in its place is an
  error, as for any file.
- **No other operation in the plan may create the same file.** It's a `PlanError` ("the plan
  already creates the file"), before anything runs and whether or not the file exists.
  Otherwise which of them applies would depend on what's on disk. The same `CreateOnce` twice is
  fine.
- **It's never recorded** in the manifest, so `status` doesn't list it. `--keep`, `--overwrite`
  and `--restore` don't affect it, except that `--restore` creates a deleted file that's
  recorded, as below.
- **A file that was deleted is created again** by the next run, since nothing remembers it.
  The exception is a file that any run has recorded, whether another generator's or this one's
  with other options: someone deleted that run's file on purpose, so it's skipped with a
  warning, once, as `CreateFile` would, and `--restore` creates it.
- **Edits in the same plan** (`AddImport`, ...) are edits like any other, and are recorded. When
  the run creates the file, they're applied as new, as for any file a run writes.
- **When a generator changes to `CreateOnce`** for a file it recorded before, the run is dropped
  from the file's record, and the record goes with its last run, without a warning. If the
  file had been deleted by hand, it's still recorded, so it stays deleted, as above.

## Alternatives considered

- **`once=True` on `CreateFile` and `Render`.** `Render`'s keywords are the template's
  variables, so `once` could no longer be one.
- **Record the file with a mark**, so a deleted one isn't created again. `status` and the
  manifest would have to explain files joinwright has no further say in.
- **Only exempt `new-generator`**, and tell authors to avoid such files. They're a common reason
  to write a generator.

## Consequences

- A file that's there for another reason is also left alone, silently. Where that would be a
  mistake, `Render` is right: it stops with a conflict.
- When `--restore` creates a file that another generator recorded, that generator's record
  stays. If the content differs, `status` says "changed by hand" for it, and that generator's
  next run stops with a hand edit. Two generators creating the same file is rare, and nothing
  is lost.
- The generator still has to choose the same path on a second run. One that numbers its files
  has to look for the one it made (the authoring guide shows how).
- Tests to add with it, from the review: run, edit the file, run again (exit `0`, file
  untouched, no warning, nothing in `status`); and `assert_idempotent` passes for a generator
  like `adr`.
