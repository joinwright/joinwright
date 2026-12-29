# 0037: Comments that someone added to a definition

- **Status:** Accepted (maintainer's reviews in PR #42, which built it for Python. #43 did for TypeScript)
- **Date:** 2026-12-26
- **Phase:** 11
- **Extends:** [ADR-0017](0017-regeneration-rules.md) (rows E4 and E5, hand edits) and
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
| `{/* … */}` between JSX elements | | Counts as code: adding one is a hand edit, and stops the run |
| The markers of a region that someone put inside it, with only comments or nothing in between | **Dropped**, with the region | **Dropped**, with the region |
| The same with code in between | Stops, since the code differs | The same |

The generator's own comments have the opposite problem, so joinwright's record of them can be wrong:

- **If only a comment changes in the generator**, the file isn't changed, but the manifest records the new comment.
  The old one in the file then looks like someone else's, and `prune` leaves the definition because of it. A project
  never gets a `# noqa` that the generator adds, and `regenerate --check` says that it's up to date.
- **A comment above the definition is never updated**, but the manifest records the new one. So `prune`, which removes
  the recorded one, leaves the old one behind on its own.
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
- **If the code was changed by hand too**, the run stops for that, as today. The message then also names the comments
  that `--overwrite` would drop.
- **If the new version's code is the same as the file's**, the run doesn't stop. It writes nothing, or
  [only the generator's comments](#when-only-comments-changed). So adding a comment stops nothing until the
  generator changes the definition.
- **In JSX, `{/* mine */}` is code**, because of its braces. Adding or deleting one is a hand edit, as today. If someone
  only changes the text in one that the generator wrote, the code is the same, and this rule applies. The same
  goes for a comment inside other braces, `{x /* mine */}`, or among attributes.

### What the user sees

```console
$ joinwright run demo
Error: 1 edit was changed by hand since joinwright made it, and the new output differs:
  m.py: function 'g' (InsertInto at the end of the module)
    The update would drop a comment that joinwright has no record of: # retried twice, see #12
Nothing was written.
Run with --dry-run --overwrite to see what would replace it; then --overwrite to replace it, or --keep to leave it as it is.
To have the update and keep the comment, either
- run with --overwrite, and then put the comment back where it belongs, or
- if it isn't about one line, as # noqa is, move it above function 'g', its decorators and any comment right above those, and run again.
[exit 3]
```

With several, each has a line of its own. If another generator made the definition, the lines of the conflict start with
`--overwrite would drop`. It says "has no record of" and not "didn't write", since
that isn't always known (see [0.2.0](#projects-that-used-020)).

- **The first way works for every comment.** The next run changes nothing and leaves the comment. The next time the
  generator changes the definition, the run stops for it again.
- **The second is for good, but not for every comment.** `# noqa`, `# type: ignore` and `// @ts-expect-error` only work
  on their line. It has to be above the decorators, since a comment between them and the definition is inside. And it
  has to be above the generator's own comment, since that one is only updated if it's
  [right above the definition](#comments-above-and-at-the-end). The hint only names decorators and a comment if there
  are any.
- **`--overwrite` is for the whole run.** If the message lists other hand edits or conflicts, it replaces those as well.
  Then the hint says `--overwrite replaces everything listed above`.
- **If several definitions stop for a comment**, the two ways are there once, and the second names each of them:
  `move them above the one they're in (function 'g'; function 'h' and its decorators)`.
- **If the code was changed by hand as well**, the names of the comments are there, with `also` in the sentence, and the
  hint stays as it is today. Putting back a changed line, or a `{/* … */}` in JSX, wouldn't help: the code
  differs again, so the next run stops.

#### A region inside the definition

If someone put a region's markers in a class, and the class is updated, that would take the region out, with what's in
it. So markers that the generator didn't write are in the way as well, but the message is about the region, and doesn't
list the markers, or comments between them, as comments:

```console
$ joinwright run demo
Error: 1 edit was changed by hand since joinwright made it, and the new output differs:
  m.py: class 'A' (InsertInto at the end of the module)
    The update would drop the region 'x', which other fills.
Nothing was written.
Run with --dry-run --overwrite to see what would replace it; then --overwrite to replace it, or --keep to leave it as it is.
To have the update and keep the region, run with --overwrite, and then put the region back in class 'A', with its markers and what's between them.
[exit 3]
```

Without a run that fills it, the first part ends after `the region 'x'`. The hint never suggests moving the region above the
definition, since what's in it belongs in the class.

| In the region | Stops | After `--overwrite` and putting it back |
|---|---|---|
| Nothing, or only comments | When the generator changes the class | The next run changes nothing |
| Code | At every run, since the code of the class differs, as today | **It stops again**, so the last line of the hint is another one |

- **Code in such a region has no lasting way out here.** `demo` wants the whole class as it generates it, and `other` wants
  code in it. `--keep` leaves the class as it is, for one run. The last line of the hint then says:
  `demo generates all of class 'A', so a region with code in it stops every run. Move the region out of the class, or change
  demo so that it no longer updates it.`
- **It has to be put back whole.** With only the markers, `other` leaves the region empty, since its content counts as
  removed by hand, and needs `--restore`. `regenerate --overwrite` leaves it out for the same reason, with the
  warning for removed edits.
- **If the generator writes the markers itself**, and another run fills them, only what's in between is in the way. It's
  the same message.

#### The flags and the checks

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

#### When only comments changed

If the generator's new version has the same code and other comments, **the comments are written if those in the file are
still as recorded**. It's an update like any other: it's in the diff, and `regenerate --check` fails until it's
done. If they aren't, the definition is left alone, without stopping or a warning, and the manifest keeps the old code, so it
says what's in the file. The new comments come with the next update of the code.

"As recorded" is about all the places a definition's comments can be in:

| | As recorded if |
|---|---|
| Inside it, regions included | They're the same comments in the same order |
| Right above it | What's directly above it is the recorded comment. Someone's own on top of that is fine, and if none is recorded, any is |
| At the end of a `const`'s line, or after a `}` | It's the recorded one, or there's none in either |

- **Someone's comment on top doesn't count**, since no update touches it. Otherwise whoever follows the second way of the
  hint would never get the generator's new comments.
- **If the file already has the new comments**, as when another setup has just written them, they're only recorded.
- **Setups with different comments don't take turns.** It's only written if this run's own recorded comments
  changed, and not because the file has another setup's.
- **If another generator recorded the same definition**, it's left alone, since that one may need its comments. A
  change of the code is a conflict there.
- **`--overwrite` doesn't change this.** Nothing stopped, so no message named the comments that would be lost.
- **A single statement works the same**, and the wrong warning goes. If the file has the same statement twice in that body,
  it's left alone. So is an `InsertInto` with several statements, or with a block such as an `if`, as for
  [replacing](0034-when-a-changed-statement-replaces-the-old-one.md). For those too, the wrong warning goes.

#### Comments above, and at the end

When the code changes, these are updated with it, as when a statement is replaced:

| Right above the definition | The new version has | |
|---|---|---|
| The recorded comment | Another one, or none | The generator's is replaced or removed. Anything on top of it stays |
| Something else, or the recorded one with someone's below it | Any | All of it stays, and the generator's isn't added |
| Someone's, and none is recorded | One | The generator's goes below it, right above the definition. If it's the same text, it isn't added again |
| Someone's, none is recorded, and the last of them is about the next line, such as `# pylint: disable-next=…` | One | The generator's isn't added |
| Nothing, though one is recorded | Any | It isn't added, since someone deleted it |

At the end of a `const`'s line, or after a `}`, the recorded one is replaced or removed. Any other stays, and the generator's
isn't added next to it. If there's none, the generator's is added,
unless one is recorded: then someone deleted it.

**A comment of the generator's never goes between a next-line directive and its code**, since the directive would then be
about the comment. That's `pylint: disable-next`, `eslint-disable-next-line`, `@ts-expect-error`, `@ts-ignore`,
`prettier-ignore`, `biome-ignore`, `deno-lint-ignore`, `noinspection`, `nosemgrep`, and anything with `ignore next`.
It isn't added above the directive either: it would no longer be right above the definition, so it would never be updated
again, and `prune` would leave it. The manifest doesn't have it, so:

- the next update does the same, and adds it once the directive is gone, also if nothing else changed;
- `prune` removes the definition, and leaves the directive, as any comment of someone's.

The third row's "same text" is new for statements too: today they'd have the comment twice.

**In TypeScript, other code can be on the same line**, as in `class K { a = 1; b = 2 }`. A comment to the end of the line
would then comment out what follows. So if code follows on the line, the generator's comment at the end isn't written, and
if there's code in front, the one above isn't. Those that are there stay. The manifest doesn't have the new one, as with
a directive.

**A comment below the generator's last statement** is neither above nor at the end. It's left alone: TypeScript writes it when the
code is first inserted, and Python never does. An update doesn't touch it, and `prune` leaves it behind when it removes
the code.

#### What the manifest says

**The manifest never has a new comment that wasn't written.** If the generator's new comment above or at the end isn't
written, the entry has the new code with the old comment there, or with none if none was recorded.

It does keep a comment that joinwright wrote and someone then changed or deleted. Without it, the next run would take
the generator's for new and write it, so two runs in a row would differ. For the same reason, two entries have the
generator's code as it is, whatever the file has: that of a definition that was there before joinwright, and that of a
second run that finds the definition there.

There's one more, which loses nothing of anyone's: **a single statement that someone changed by hand to the new version**.
With `# a` above `g = f(1)`, someone writes `g = f(2)`, and the generator then makes `# b` and `g = f(2)`. Its old
code isn't in the file any more, so joinwright takes the statement for one that's there already. The file keeps `# a`,
and the manifest has the generator's code, with `# b`.

And a comment below the generator's last statement is in the manifest as the generator has it now, though an update
doesn't write it.

**If joinwright can't compare the comments, the run fails** and writes nothing. An error there never counts as "no
comments in the way".

#### The same change by hand

If someone changes the code by hand to what the generator then makes, the file has the new code already, and only the
comments differ. That's an update of the code that needs no writing, so the comments go by the rules for one, except that
it never stops:

| In the file | |
|---|---|
| No comment inside that's in the way | The generator's new comments are written, also one that someone had deleted |
| One that's in the way | The file stays as it is. The manifest gets the code as it's in the file, without the comments that are in the way. So the next update only names those |

If the generator's comments didn't change, nothing is written.

### Compared with replacing a statement and `prune`

| | Updating a definition (this) | Replacing a statement (ADR-0034) | `prune` (ADR-0032) |
|---|---|---|---|
| Someone's comment inside it | Stops the run | The new statement is added next to the old one, with a warning | The code is left, with the reason |
| Someone's at the end of its line | Python: inside, so it stops. TypeScript: stays | Stays | Goes with the line |
| Someone's directly above it | Stays | Stays | Stays |
| The generator's inside it | Updated or removed with the code | The same | Goes with the code |
| The generator's directly above it | Updated or removed if it's as recorded, and stays otherwise | The same | Goes if it's as recorded, and stays otherwise |

- **All three refuse to lose a comment inside.** Only the way out differs. A definition can't be added next to
  the old one, since the file would then define the name twice, and an update can't be skipped quietly, since the rest of
  the run may need it.
- **All three will compare comments the same way.** Today, in Python, `prune` and replacing a statement miss a comment with
  the same text as one of the generator's, and take `#note` that a formatter made `# note` for someone else's.
- **`prune` already removes the generator's comment above** if it's as recorded. It only left one behind because an update
  recorded a comment that it hadn't written.
- **`prune` still takes a comment at the end of a line** that it removes. It's about that line, and the line was asked
  to go.

### Projects that used 0.2.0

The manifest needs nothing new. It has always had the code of each edit with its comments, so the rule works from the
first run, and `version` stays as it is.

- **One case stops although nobody added anything.** If a generator changed only a comment while the project used 0.2.0,
  the manifest has the new comment and the file the old one. joinwright can't tell that from a change by hand. So the
  next update of that definition stops once and names the old comment. `--overwrite` or deleting the comment solves
  it, and the record is right from then on. If the new version still has the old comment, it doesn't stop.
- **For the same reason, such a project may not get the generator's comments.** What's in the file isn't as recorded,
  so a change of only comments isn't written, and one above a definition stays the old one. If the generator added a
  `# noqa` while the project used 0.2.0, it comes with the next change of the code.
- **Doubled comments at the end of a `const` stay**, but no more are added.
- **Comments that an update dropped before are gone.** Git has them.

### What it doesn't see

- **A generator's comment that someone moved.** If they moved its `# noqa` from one line to another, the next update puts it
  back on the generator's line, and it's gone from theirs. Today's updates do that too. A change of only comments
  does it as well, unless the move changed the order of the comments.
- **A generator's comment inside the definition that someone deleted.** The next update of the code writes it again.
  Nothing anyone wrote is lost, and in a 0.2.0 project a missing comment may never have been there.
- **A comment that someone added and the new version happens to have too**, in another place. It's then there once, where
  the generator has it.
- **A comment that libcst drops.** At the end of a Python file, below its last indented block, a comment can be indented less
  than the block but not be at the margin. If another one like it follows, or a line of only spaces, any edit of the file
  loses the first, as in 0.2.0. The parser doesn't keep it. Here, that's `# one`:

  ```text
  class A:
      x = 1
    # one
    # two
  ```

  It's the same below a function or an `if`, and with blank lines in between. With code below, nothing is lost. It's on the
  [roadmap](../roadmap.md).
- **Comments in config values**, such as a TOML or YAML list that `SetKey` wrote and someone added a comment to. A
  changed value drops them today, too. That's not a definition, and isn't part of this. It's on the
  [roadmap](../roadmap.md), and a known limit in the changelog.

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
- **Never write a change of only the generator's comments**, as today. Projects would then not get a `# noqa` that the
  code needs, although a file that's written whole does.
- **Stop for it if someone's comment is in the way.** Nobody should have to do something because of the text of a
  generator's comment.
- **A hint that only says to move the comment above the definition.** It breaks `# noqa`, and with a decorator, people
  would put it where it's still inside.

## Consequences

- Runs that pass today can stop, so it goes under **Breaking** in the changelog.
- Someone who needs a `# noqa` inside a generated function has to put it back at each update of it. The authoring guide
  says so, and that a generator should write the ones its code needs. Projects then get them.
- A generator that changes the text of a comment changes the files of its projects, and `regenerate --check` fails until
  someone runs it. Before, neither happened. That's in the changelog as well.
- Only the built-in backends have it so far, as with moving a definition. Updates by a package's backend work as before.
