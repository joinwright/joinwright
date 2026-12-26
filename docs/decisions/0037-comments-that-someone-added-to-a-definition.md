# 0037: Comments that someone added to a definition

- **Status:** Proposed
- **Date:** 2026-12-26
- **Phase:** 11
- **Would extend:** [ADR-0017](0017-regeneration-rules.md) (rows E4 and E5, hand edits) and
  [ADR-0034](0034-when-a-changed-statement-replaces-the-old-one.md) (what moves with a definition)

## Context

A generator adds a function or class, someone writes a comment in it, and the next version of the generator
updates it. The comment is gone, without a word. joinwright finds hand edits by comparing the code, and comments
aren't code.

This is what an update does with comments today, in 0.2.0 and on `main`:

| The comment is | Python | TypeScript |
|---|---|---|
| Directly above the definition | Stays | Stays |
| On a line of its own inside it, also below its last statement | **Dropped** | **Dropped** |
| At the end of a line inside it, the `def` or `class` line included | **Dropped** | **Dropped** |
| At the end of a decorator's line, or between decorators and the definition | **Dropped** | **Dropped** |
| At the end of its last line | **Dropped**, since that line is part of the body | Stays, after the `}` or `;` |
| In the value of a `const`, such as an object | | **Dropped** |

The generator's own comments have the opposite problem, so joinwright's record of them can be wrong:

- **If only a comment changes in the generator**, the file isn't changed, but the manifest records the new comment.
  The old one in the file then looks like someone else's, and `prune` leaves the definition because of it.
- **A comment above the definition is never updated**, and `prune` leaves the old one behind on its own.
- **A comment at the end of a TypeScript `const`** is added next to the old one at each update:
  `const g = 3; // eol 3 // eol 2 // eol 1`.
- **If only the comment of a statement changes**, as in `app = f(1)  # new text`, the run warns that the statement
  is no longer generated, although it is.

## Decision

**An update never drops a comment that joinwright has no record of. The run stops, as for any other change by hand.**
Nothing is written, and `--keep` and `--overwrite` work as they do now.

This goes for a definition that's updated by its name: a function or class, a method, and in TypeScript also a `const`,
`let`, `var`, field, enum, interface or type.

### Which comments are in the way

A comment inside the definition is in the way if both are true:

1. it isn't in the code that the manifest has for this definition, so joinwright didn't write it, as far as it knows;
2. it isn't in the new version either, so the update would lose it.

"Inside" is what the table above shows as dropped. Comments are compared by their text, and each counts as
often as it's there:

| The generator wrote | In the file | The new version has | |
|---|---|---|---|
| `# note` | `# note` | `# note` | Updated |
| `# note` | `# note` | `# better note` | Updated: the generator changed its own comment |
| `# note` | `# note` | None | Updated: it removed its own comment |
| `# note` | `# note` and `# mine` | Anything without `# mine` | **Stops** |
| `# note` | `# my note` | `# note` | **Stops**: someone changed it, so it's theirs |
| `# note` | None | `# note` | Updated, and the comment is back |
| None | `# mine` | `# mine` | Updated: nothing is lost |
| One `# noqa` | Two `# noqa` | One `# noqa` | **Stops**: one of the two was added |
| One `# noqa` | Two `# noqa` | Two `# noqa` | Updated |

- **Spaces don't count**, so `#note` and `# note` are the same. Otherwise a formatter would turn the
  generator's comments into someone else's. That includes the indentation of a `/** … */`.
- **If several runs recorded the definition**, such as two setups of a generator, a comment that's in the code of any
  of them is joinwright's.
- **A definition that was there before joinwright** has the generator's code in the manifest. So the comments that the
  user had in it count as theirs, and it stops.
- **If the code was changed by hand too**, nothing is new: the run stops for that, with the message it has today.
- **If the new version's code is the same as the file's**, nothing is written, so there's nothing to lose, and the run
  doesn't stop. That's also why adding a comment stops nothing until the generator changes the definition.

### What the user sees

```console
$ joinwright run demo
Error: 1 edit was changed by hand since joinwright made it, and the new output differs:
  m.py: function 'g' (InsertInto at the end of the module)
    The update would drop a comment that joinwright has no record of: # retried twice, see #12
Nothing was written.
Run with --dry-run --overwrite to see what would replace it; then --overwrite to replace it, or --keep to leave it as it is.
To have the update and keep the comment, move it to directly above function 'g' and run again.
[exit 3]
```

With several, each has a line of its own. It says "has no record of" and not "didn't write", since
that isn't always known (see [0.2.0](#projects-that-used-020)).

| | What it does |
|---|---|
| Neither flag | Stops with exit `3`, listed with any other hand edits and conflicts |
| `--overwrite` | Writes the new version. The comments inside are gone, those above stay. No extra warning: the message above names them, and `--dry-run --overwrite` shows the diff |
| `--keep` | Leaves the whole definition as it is, comments and old code, with today's warning, and does the rest of the run. The next run stops again, as for other hand edits, until the comment is moved or `--overwrite` is used |
| `regenerate` | The same, for each run it repeats |
| `regenerate --check` | Exits with `3`, as when a run can't be repeated. With `--keep`, it passes if nothing else is out of date |
| `status` | Shows `ok`, as today |
| `status --check` | Passes, as today |

- **`status` stays as it is**, before the update and after `--keep`. Its question is whether someone changed generated
  *code* ([ADR-0035](0035-checks-for-ci-and-pre-commit.md)), and it can't know whether the generator will ever
  change this definition. If a comment failed `status --check`, a team with the pre-commit hook couldn't add a
  `# noqa` to a generated function.
- **That differs from a file that a generator writes whole**, and from a marked region. Those are compared as text, so a
  comment in one is "changed by hand" in `status` already, and a run that changes it stops. Nothing changes there.
- **If another setup of the same generator made the definition**, this run would update it with a warning today. With a
  comment in the way, it stops as above. If another *generator* made it, that's a conflict already, and the
  message names the comment too, since `--overwrite` would drop it.

### The generator's own comments

- **If only comments changed in the generator, nothing is written**, as today. The manifest then keeps the old code, so
  it says what's in the file. The new comment comes with the next change to the code. For a statement, the wrong
  warning goes.
- **A comment directly above the definition is updated with it**, if it's still exactly as recorded. If someone changed
  it, or wrote between it and the definition, everything above stays as it is.
- **The comment at the end of a `const`'s line, or after a `}`, too.** If it's not the recorded one, it stays, and the
  generator's isn't added next to it.

The last two are what replacing a statement does already.

### Compared with replacing a statement and `prune`

| | Updating a definition (this) | Replacing a statement (ADR-0034) | `prune` (ADR-0032) |
|---|---|---|---|
| A comment of someone's inside it | Stops the run | The new statement is added next to the old one, with a warning | Left in the file, with the reason |
| At the end of its line | Python: inside, so it stops. TypeScript: stays | Stays | Goes with the line |
| Directly above it | Stays | Stays | Stays |
| The generator's own, unchanged in the file | Updated or removed with the code | The same | Goes with the code |

- **All three refuse to lose a comment inside.** Only the way out differs. A definition can't be added next to
  the old one, since the file would then define the name twice, and an update can't be skipped quietly, since the rest of
  the run may need it.
- **All three will compare comments the same way.** Today, in Python, `prune` and replacing a statement miss a comment with
  the same text as one of the generator's, and take `#note` that a formatter made `# note` for someone else's.
- **`prune` still takes a comment at the end of a line** that it removes. It's about that line, and the line was asked
  to go.

### Projects that used 0.2.0

The manifest needs nothing new. It has always had the code of each edit with its comments, so the rule works from the
first run, and `version` stays as it is.

- **One case stops although nobody added anything.** If a generator changed only a comment while the project used 0.2.0,
  the manifest has the new comment and the file the old one. joinwright can't tell that from a change by hand. So the
  next update of that definition stops once and names the old comment. `--overwrite` or deleting the comment solves
  it, and the record is right from then on. If the new version still has the old comment, it doesn't stop.
- **For the same reason, a comment above a definition may stay the old one** in such a project.
- **Doubled comments at the end of a `const` stay**, but no more are added.
- **Comments that an update dropped before are gone.** Git has them.

### What it doesn't see

- **A generator's comment that someone deleted or moved.** An update writes it where the generator has it. Nothing
  anyone wrote is lost, and in a 0.2.0 project a missing comment may never have been there.
- **A comment that someone added and the new version happens to have too**, in another place. It's then there once, where
  the generator has it.
- **A hand edit that's the same code as the new version.** It's recorded as the generator's (E5), whose
  comments may differ from those in the file. Those then count as someone's, so a later update may stop.
- **Comments in config values**, such as a TOML or YAML list that `SetKey` wrote and someone added a comment to. A
  changed value drops them today, too. That's not a definition, and isn't part of this.

## Alternatives considered

- **Carry the comments over to the new version.** It's what people want most, but the line a comment is about may have
  changed or gone, and a comment next to the wrong code is worse than a run that stops. It could be done for lines
  that are the same in both versions, but the rest would still need this rule. It's a part of the 3-way merge, and
  can come later without breaking anything.
- **Update it, and list the dropped comments in a warning.** The text is then only in the terminal, or in a CI log.
- **Leave the definition as it is, with a warning, and do the rest**, as `--keep` does. The rest of the run may
  need the new version, such as a new parameter that a call now passes.
- **Move the comments to above the definition.** `# noqa` or `# type: ignore` does nothing there, and others lose
  what they're about.
- **Count every comment as code**, so any difference is a hand edit. Deleting one of the generator's comments would
  then stop runs, and so would every comment that 0.2.0 recorded and never wrote. `status --check` would fail for
  a `# noqa`.
- **Write the file if only the generator's comments changed.** Then a new text for a comment changes every project, and
  stops for anyone who has a comment there.

## Consequences

- Runs that pass today can stop, so it goes under **Breaking** in the changelog.
- Someone who needs a `# noqa` inside a generated function has to choose at each update of it. The authoring guide
  says so, and that a generator should write the ones its code needs.
- Edit backends from packages get an optional method for it. Without that, updates work as they do today.
