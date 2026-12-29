# 0038: Updating a package's operations in place

- **Status:** Proposed
- **Date:** 2026-12-28
- **Phase:** 11
- **Extends:** [ADR-0017](0017-regeneration-rules.md) (rows E3 to E6),
  [ADR-0030](0030-changing-the-options-of-an-earlier-run.md) (values that several runs set) and
  [ADR-0034](0034-when-a-changed-statement-replaces-the-old-one.md) (replacing statements)

## Context

A package can bring its own operations and the edit backend for them ([ADR-0014](0014-edit-backends.md)). Say a
generator makes `Env("Dockerfile", "PORT", "8080")`, and its next version makes `"9000"`. Nobody touched the file. On
`main`, and in 0.2.0:

| If the file has another value, the backend's `apply()` | The next run |
|---|---|
| raises a `ConflictError` | Stops, and `--overwrite` doesn't help |
| adds a line | Succeeds, and both lines are in the file |

It makes no difference which optional methods the backend has. ADR-0017 says that its rules for edits hold for packages'
operations too, and the documentation of `EditBackend` doesn't say that `identity()`, `same_thing()` and `replace()` are for
joinwright's own.

The reasons are in the engine:

- An operation is matched with its record by all its recorded fields, the value included, before `identity()` is asked.
- An old version is only looked for if the operation is an `InsertInto` or an `AppendToArray`, and only if `apply()` would add
  the new one, not if it raises.
- What another run set, and what `--overwrite` replaces, is only known for `InsertInto`, `SetKey` and `ReplaceRegion`.

There's a fourth problem next to it: **`joinwright prune` and `forget --prune` never remove a package's edit** from the
command line. They say "it's of a kind that isn't installed", because they look at the records before they load the
installed backends.

## Decision

**With `identity()` and `replace()`, a package's operation is updated as a `SetKey` is.** Without an identity, `same_thing()`
and `replace()` work as they do for a statement. No new method is needed.

### Which methods do what

| The backend defines | A changed operation |
|---|---|
| `identity()` and `replace()` | Is updated in place, by its name, with the rules below |
| `same_thing()` and `replace()` | Replaces the old one if ADR-0034's conditions for a statement hold, also if `apply()` raises for the new one |
| All three | If `identity()` gives a name, that decides, and `same_thing()` isn't asked. If it gives `None`, `same_thing()` decides |
| Anything else, or nothing | Behaves as now |

`remove()` is only for `prune`, as now. `identity()` alone changes nothing, since a backend may define it only for the messages.

Two operations are about the same thing if they're of the same class, in the same file, and have the same identity. So **the
identity has to say everything that tells two things apart**, and nothing that can change: `variable 'PORT' in stage
'build'`, and not `variable 'PORT'` if each stage can have its own.

### With `identity()` and `replace()`

What's in the file is found out with `apply()`, as for any operation: it changes nothing, it raises a `ConflictError`, or it
would add something.

| Recorded by this run? | In the file | The new version differs | Flag |
|---|---|---|---|
| Yes | As recorded | **Replaced**, whether `apply()` would raise or add a line | |
| Yes | Changed by hand | **Hand edit**, exit `3`. If it was changed to the new version, it's recorded | `--overwrite`, `--keep` |
| Yes | Removed | Skipped, with a warning once | `--restore` |
| No | Another value, which nobody recorded | **Conflict**, exit `3` | `--overwrite` |
| No, or yes | Another value or the same, which other runs recorded | See [below](#two-runs-that-set-the-same-thing) | `--overwrite` |

The messages are those that a `SetKey` gets, with the identity in the place of the key:

```console
$ joinwright run dock
Error: 1 edit was changed by hand since joinwright made it, and the new output differs:
  Dockerfile: variable 'PORT'
Nothing was written.
Run with --dry-run --overwrite to see what would replace it; then --overwrite to replace it, or --keep to leave it as it is.
[exit 3]
```

**`replace(source, old, new)` gets a wider contract.** Today `old` is always there as it was made. For an operation with an
identity, `--overwrite` also calls it when it isn't. Then it has to replace whatever has that identity:

| Situation | `old` is |
|---|---|
| The recorded one is there | The recorded one, of this run or of another. If the file has several with that identity, it's the one to replace |
| It was changed by hand | The recorded one, which isn't there any more |
| Nobody recorded what's there | `new` itself |

It may still raise a `ConflictError` with the reason. Then the run stops with that, and doesn't offer `--overwrite`. No release
has `replace()` yet, so no backend relies on the narrower one.

**joinwright checks the result.** If `apply()` would still change something after `replace()`, the run fails and names the
backend. Otherwise the manifest would have a value that isn't in the file.

**`apply()` should raise a `ConflictError` if the thing has another value.** If it adds a line instead, joinwright can still
replace what a run recorded. But it can't tell a value changed by hand from one that was removed, so that's skipped as
"removed by hand", and the user's own line is left next to the new one.

### Two runs that set the same thing

As for a `SetKey`, by ADR-0030:

| The other run is | If the values differ |
|---|---|
| An earlier run of the same setup | This run takes its record over, and replaces the value |
| Another setup of the same generator, which has `identity=` | Replaced, with a warning that names the other |
| Another run of a generator without `identity=` | Conflict, with the hint about `identity=` |
| Another generator | Conflict that names it |

`--overwrite` replaces it, and it's then recorded for this run only. This also holds if `apply()` would add a second line:
a recorded value with the same identity counts as a conflict.

Without an identity, it's as for a statement: another setup's is replaced with a warning, and next to another generator's, the
new one is applied as now.

### `regenerate` and `prune`

- **`regenerate`** repeats the runs with the same rules, and a run whose turn is still to come doesn't stand in the way.
  Two generators that both change to the same new value can do so together. After `--overwrite`, the run that lost the value
  leaves it alone.
- **`prune`** removes the new version once it's no longer generated, if the backend has `remove()`. What was changed by hand
  stays, and so does what was there before joinwright.
- **`prune`, `forget --prune` and every run load the installed backends** before they look at records, if the manifest has
  an operation from a package. `status` does that already.

### Manifests from 0.1.0 and 0.2.0

They record a package's operations as 0.3.0 does, with all fields. So the first run with 0.3.0 can update what's there, and
the manifest's version doesn't change.

If a project already has both lines, that isn't repaired by a run, as for statements. The current one is updated, the other
stays marked as no longer generated, and `prune` removes it.

### What it doesn't do

- **A field that a new version of the package renamed or removed.** The old record can't be made into an operation then, so
  the new one is applied as now.
- **Comments.** What an update does with them is up to the backend's `replace()`.
  [ADR-0037](0037-comments-that-someone-added-to-a-definition.md) is only for Python and TypeScript.
- **joinwright's own operations in a package's backend**, such as `InsertInto` on `.go` files. They have
  `replace=True`, and work as now.

## Alternatives considered

- **A new method**, such as `update(source, op)`. It would say more clearly that the old value doesn't matter, but backends
  would need both, for statements and for values. `replace()` can do it with the contract above.
- **A `replace` field on the package's operation**, as `InsertInto` has. It would be recorded in the manifest with the
  other fields, and every package would have to add it.
- **Take out the old one with `remove()` and apply the new one.** That loses its place in the file, and the order can
  matter, as in a Dockerfile.
- **Only `same_thing()` and `replace()`, for everything.** It compares two operations, so it can't say what a value that
  someone changed by hand is. It would also have to be asked about every pair, where a name can be looked up.
- **Use `identity()` alone**, and report a changed value as a hand edit. Backends that define it for messages would stop
  runs that pass today.
- **Release 0.3.0 with the limit documented.** `replace()` would then be released with the narrow contract, and changing it
  afterwards could break backends.

## Consequences

- A backend whose identity is too short, such as `variable` without the name, would replace the wrong thing. A plan
  that has both already fails, with "the plan has Env for … twice", so authors see it early.
- `EditBackend` and the authoring guide say what each method is for, and which ones are needed together.
- A run can stop where it added a second line before: if another generator set the thing. That's only for backends that
  define `replace()`, so it can't happen to one written for 0.2.0.
