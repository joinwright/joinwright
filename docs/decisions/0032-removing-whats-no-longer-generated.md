# 0032: Removing what's no longer generated

- **Status:** Accepted (maintainer decisions in PR #35)
- **Date:** 2026-12-24
- **Phase:** 11

## Context

When an option is turned off or a generator changes, a run warns about what it no longer makes and marks
it `stale` ([ADR-0017](0017-regeneration-rules.md)). Someone then removes it by hand. joinwright could do
that, since it knows what it wrote, but it must never remove something that's still generated, that the
user changed, or that was there before.

## Decision

### `joinwright prune [PATH…] [--keep PATH] [--dry-run]`

- It removes what's marked as no longer generated and is still exactly as joinwright wrote it. It lists
  what it leaves, with the reason. `--dry-run` shows the diff and writes nothing.
- **`run` and `regenerate` still never remove a file or a setting.** Their warnings about what's no longer
  generated become one list, which names `prune`.
- Like `status` and `forget`, it reads the manifest and runs no project code, so it works when the
  generator is gone, and on what 0.1.0 and 0.2.0 marked.
- `PATH…` limits it to those files, or the files in those folders. `--keep PATH` leaves what's marked in that file as it is and drops the
  records: it's then the user's.
- Everything is written at once, or nothing is.

### A whole recorded run

`prune` only sees what a run has marked. For a setup nobody wants any more, or a generator that's gone,
`joinwright forget --prune route --name billing` removes what that run made. With `--all` it does so for
every run of the generator.

- It treats all entries of the run as no longer generated, and then follows the rules below.
- `--prune` and its `--dry-run` go before the generator's name, like `forget`'s other flags
  ([ADR-0031](0031-repeating-the-recorded-runs.md)).
- What it has to leave stays recorded, marked as no longer generated, as after `prune`. `regenerate`
  skips such a run. A plain `forget` drops those records too.
- Where `regenerate` can't find a generator, it names both commands, and says that after a plain `forget`
  joinwright can't remove the files any more.

### What another record needs stays

Records can overlap, so `prune` compares names, keys and files, not whole entries. A **live** record is one
that isn't marked as removed or as no longer generated, of any run, the same one included.

| No longer generated | Live | What `prune` does |
|---|---|---|
| `from a import x, y` | `from a import x` | Removes `y` |
| `tool.x = {a = 1, b = 2}` | `tool.x.a = 1` | Removes `b` |
| An array set with `SetKey` | `AppendToArray` to it | Leaves the array |
| A file | An edit in it, also one that was already there when it was made | Leaves the file |
| A function, class or table | An edit in it | Leaves it |
| An edit | A file that's exactly as recorded, with that code in it | Leaves the code |

- If a live record needs all of an entry, only the entry goes. A run does the same, so a generator that
  goes from `from a import x` to `from a import x, y` no longer warns about the first.
- If the project's own code still needs part of an entry, such as one name of an import, the entry is
  rewritten to that part.
- A file, array or definition that's left because of a live edit in it stays recorded, so a later `prune`
  can remove it. In the last row, the entry goes: the file's own record covers the code.
- "As joinwright wrote it" is about the rest, without the parts a live record needs. So `b` also goes
  when a run has since set `tool.x.a` to `2`.

### What else it leaves

| Left | Its record |
|---|---|
| What was there before joinwright ([ADR-0033](0033-recording-what-was-there-before-joinwright.md)) | Goes, without a warning |
| The same, if joinwright's version replaced it (`replaced`, ADR-0033) | Goes, after it's listed once |
| Files and edits changed by hand | Stays |
| An import, or a name of one, that the file still uses | Stays |
| A variable, function, class or class member whose name the rest of the file still uses (added in the review of PR #36) | Stays |
| What it can't check: a file that doesn't parse, or an unknown kind | Stays |
| Dependencies (ADR-0033 says which entries), since the project's own code may use them | Goes, after it's listed once |
| `CreateOnce` files, which were never recorded ([ADR-0024](0024-create-once.md)) | There's none, so it can't list them |

- **A record that stays keeps the user's options:** if the feature is turned on again, a changed file is
  still a hand edit, and `--keep` works. The next `prune` tries again, for example after the last use of an
  import is gone. `--keep PATH` is how to say "this is mine".
- **What counts as a use:** the name in the code that's left, also in another run's edit. What's in the
  definition itself doesn't count, nor what's in anything the same `prune` removes, so two functions that
  only use each other both go. A name defined in a function only counts in that function, and a member of a
  class wherever something has an attribute of that name. `app = wrap(app)` defines nothing: it changes what
  was there. A region counts by what the code in it defines.
- **Order:** statements and other edits first, then imports, then files. So an import that only a removed
  statement used goes too, and a file is compared after the edits in it are gone.

### What a removal leaves behind

- **Tables and mappings stay, even if they're empty.** Removing one can change what a file means: in a
  GitHub workflow, `workflow_dispatch: {}` turns a trigger on.
- **A function or class whose body becomes empty gets `pass`.**
- **A region goes with its markers**, unless the user placed them (ADR-0033). Then it's emptied, so
  turning the feature on again puts it back in the same place.
- **Folders that become empty go**, and so does a folder with only `__pycache__` left in it. Python can
  import either one.
- **Comments stay**, apart from one at the end of a removed line. In YAML, the comment above the next key
  is protected as in [ADR-0020](0020-json-and-yaml-backends.md).
- **A YAML anchor that loses its last use stays**, when a value is replaced too.

## Alternatives considered

- **`run` and `regenerate` remove it by themselves.** An option left out by mistake would then delete
  files. That nothing is deleted is what makes ADR-0030's warning enough.
- **`regenerate --prune`.** A new flag of `run` or `regenerate` can clash with a generator's option
  ([ADR-0029](0029-the-public-api-and-what-stays-stable-in-0-x.md)).
- **Drop the record of everything `prune` leaves**, so it's listed only once. `prune` would then have a
  single try, and turning the feature on again would be a conflict that only `--overwrite` gets past.
- **Remove empty tables.** joinwright doesn't know whether it made them.
- **`DeleteFile` and `MoveFile` ops.** `prune` covers what a generator made itself. Deleting or moving the
  user's files is a different promise. They stay on the roadmap.
- **A Python function for `prune`.** Not yet, as for `regenerate`.

## Consequences

- Updating a project after a feature is turned off takes two commands.
- `prune` can't see whether other files use a function or module it removes. The project's tests and type
  checker can, and `--dry-run` and Git are the way back.
- Edit backends get an optional method that removes an edit, or a part of it. Without it, a package's
  edits are left, as something `prune` can't check. A second one, also optional, says whether the file still
  uses what's gone.
- What was changed by hand is listed by every `prune` until someone uses `--keep PATH`.
