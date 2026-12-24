# 0033: Recording what was there before joinwright

- **Status:** Accepted (maintainer decisions in PR #35)
- **Date:** 2026-12-24
- **Phase:** 11

## Context

If a line, value or file that a run wants is already there, the run records it like its own (F2 and E2 in
[ADR-0017](0017-regeneration-rules.md)). That's fine for updating. But once the generator stops making it,
0.2.0 tells the user to remove a line that was theirs, even if their code uses it, and `prune`
([ADR-0032](0032-removing-whats-no-longer-generated.md)) would remove it.

## Decision

### An entry says what was there before

```toml
[[edits]]
path = "main.py"
op = "AddImport"
code = "import os"
adopted = true
run = { generator = "demo", options = { extra = true } }
```

- **`adopted = true`**: all of it was there before.
- **Parts of an entry:** if the file had `from a import x` and a run adds `x` and `y`, the entry says
  `adopted = ["x"]`. The list has:
  - for `AddImport`, the names;
  - for a `SetKey` whose value is a mapping, the keys directly in it;
  - for `ReplaceRegion`, `"markers"`, if the user placed empty markers and the run filled them.
- **`--overwrite`:** if no entry covered what it replaces, that was there before too, so the entry gets the
  mark. joinwright's own file or value that was changed by hand and then overwritten doesn't get it.
- **What another entry already covers wasn't there before joinwright.** The new entry takes over that
  entry's mark, or has none.
- **What an edit finds in a file that joinwright generated** is marked, as the edit didn't put it there.
- **The mark stays when a run updates the value.** If the user had `n = 1` and the generator now sets `2`,
  it's still marked. It goes if the value is removed and a run makes it again.
- **Dependencies are never marked**, since `prune` never removes them. That's every `AddDependency`, and an
  `AppendToArray` of a requirement in the lists that
  [ADR-0034](0034-when-a-changed-statement-replaces-the-old-one.md) names.

When an entry with `adopted = true` is no longer generated, its record is dropped without a warning, and
what's in the project stays. With a list, that applies to the parts in it. The exception is an entry that also
has `replaced`:

### If joinwright's version replaced it

What stays may not be what was there before. If a generator's `release.yml` replaced the user's, it would keep
running after its option is turned off, and nothing would say so. So the entry then also has
`replaced = true`:

```toml
[[files]]
path = ".github/workflows/release.yml"
hash = "sha256:7d2f0c…"
adopted = true
replaced = true
runs = [{ generator = "demo", options = { release = true } }]
```

- It's set when `--overwrite` replaces what was there, and when a run updates something it had adopted.
- When it's no longer generated, it's in the run's warning and marked, like anything else. `prune` doesn't
  remove it, but lists it once, with the reason, and drops the record.

### `version = 2` only where it's needed

A new field raises the manifest's version ([ADR-0029](0029-the-public-api-and-what-stays-stable-in-0-x.md)).
joinwright writes `version = 2` while there's an entry with the mark, and `version = 1` otherwise. 0.2.0
reads the second, and says to upgrade for the first.

### Entries without the mark

An entry from 0.1.0 or 0.2.0 doesn't say whether its line was there before, and `prune` takes it for
joinwright's. That isn't only about the past: a teammate who's still on 0.2.0 keeps adding such entries to a
`version = 1` manifest. So "`prune` never removes what was there before" holds only for entries written
by 0.3.0 or later, and the guide says to look at `--dry-run` first.

## Alternatives considered

- **No new field**: `prune` lists what it removes, and the user looks. It breaks the promise that joinwright
  never removes what it didn't make, for good.
- **Always write `version = 2`.** Then old entries can be told from new ones, but every team has to upgrade
  at once, also those with nothing to gain.
- **Drop the record without a warning after `--overwrite` too**, and only document it. Adding the field later
  would raise the manifest's version once more.
- **Only `true`, for a whole entry.** It can't say that `x` was the user's and `y` wasn't. Either the user's
  `x` would be removed, or `y` could never be.

## Consequences

- A team in which one person's 0.3.0 marks something has to upgrade together. Projects that had a setting or
  import that a generator also wants will get there, so it isn't rare.
- A dependency that was there before still gets the warning when it's no longer generated. `prune` then lists
  it once and drops its record.
- What `--overwrite` replaced is never removed by `prune`, even though the user's version is gone. For a
  mapping, that's the keys it had before. `prune` lists it once, and then it's the user's to remove.
- A manifest written by 0.1.0 and one by 0.2.0 become test files.
