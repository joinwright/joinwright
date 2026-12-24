# Phase 10 decisions brief

**Status:** decided in the review of #31, apart from the four points it asked to settle first. Those
are answered below, for the next review. The decisions become ADRs, and this file is deleted before
this PR merges. The commands and their output are
in [`phase-10-mockups.md`](phase-10-mockups.md).

joinwright 0.1.0 protects hand edits, but it treats every set of options as a run of its own. So a
generator with on/off features (`project-kit` has about 20 options) can't change one: it conflicts
with its own earlier edits. And after a generator improves, the old options have to be found in the
manifest and retyped. This phase fixes both.

Each decision has options and a recommendation, then what was decided.

| # | Decision | Recommendation |
|---|---|---|
| [D1](#d1-the-same-setup-or-a-separate-run) | How to tell an option change from a separate run | The generator declares which options make a separate setup |
| [D2](#d2-how-its-declared-and-the-default) | How that's declared, and what happens without it | `identity=("name",)`; without it, as today with a better message |
| [D3](#d3-values-shared-by-two-setups) | A value or block that two setups share | The rules files already have: update with a warning, or conflict |
| [D4](#d4-options-the-new-run-leaves-out) | Options the new run leaves out | Back to their default, with a warning |
| [D5](#d5-what-the-new-options-no-longer-make) | What the new options no longer make | Warn once; removing it by hand isn't held against it |
| [D6](#d6-the-regenerate-command) | How `regenerate` looks | `joinwright regenerate [GENERATOR] [its flags]` |
| [D7](#d7-order-and-failures) | Its order, and when a run fails | Files before the edits to them; all runs or none |
| [D8](#d8-runs-that-cant-be-repeated) | Runs that can't be repeated | An error that names them; nothing dropped silently |
| [D9](#d9-the-manifest) | Whether the manifest changes | No change of format |
| [D10](#d10-checkpoints-and-version) | How the phase is split, and its version | Three PRs, released as 0.2.0 |

## What was checked

Every claim in the report was run against 0.1.0, and is right. More came up on the way:

| Found | Where it goes |
|---|---|
| `SetKey`, `ReplaceRegion` and `InsertInto` of a function or class all conflict when an option changes. `AddImport`, `AppendToArray`, `AppendToList` and `InsertInto` of a statement add a second entry next to the first, without a warning. `AddDependency` leaves the requirement as it is. | D1, D5 |
| After `--overwrite`, the replaced run's record stays, so `status` calls joinwright's own change "changed by hand". | D3 |
| When two runs set the same value and one later changes it, it takes the value over **silently**. The other's next run then stops with a hand edit nobody made. | D3 |
| The missing warning for `strict.txt` follows from ADR-0016 and ADR-0017: a run looks only at entries with exactly its own options. So it's as designed, but it has the same cause as gap 1, and the same fix. | D1, D5 |
| If you remove a file after the "no longer generated" warning and later want it again, it's skipped as "deleted by hand". | D5 |
| If one generator edits a file that another one created, the first one's next run calls that a hand edit. | D7 |

The recommendations for D1, D5 and the order in D7 were tried in a throwaway prototype outside the
repository, about 60 lines on top of 0.1.0's engine. "Tested" below means that. None of it is in
this PR.

---

## Settled after the review

The review found four places where the recommendations contradicted a promise of the plan. Each was
reproduced, and the answers to 1, 2 and 4 were tried in the prototype.

### 1. A shared value stays with the run that holds it (D3, D7c)

The manifest says which run wrote the value or file that's there now: that run **holds** it.
`regenerate` leaves it to that run, and another recorded run that wants something else skips it,
without a warning. Its other output is updated as usual. This replaces D7c: it's no longer a
conflict.

- It holds for every form of `regenerate`, also when only the other run is repeated, and for two
  generators. A change of option on the command line is the exception: that's a new wish, so D3
  applies, as for `run`.
- After an upgrade, the holder's new version is written. If the other run then wants the same, both
  are recorded again.
- If the holder no longer makes it, the other run gets it, in the same `regenerate`.
- If two runs hold it together and come to disagree, D3 applies once, and the last one then holds it.
- *Tested:* the review's sequence, for a file and for a `SetKey`, then `regenerate`: no change, the
  manifest included. The same after an upgrade.

**A.** The rule above (chosen). **B.** The last run in D7a's order wins: `regenerate` would undo the
user's last `run`. **C.** A conflict, as in the brief: blocked by a state that `run` accepted.

### 2. `joinwright forget` drops a recorded run (D7b, D8)

```console
$ joinwright forget service --name billing
```

- It removes the run from the manifest and changes no other file. The run is given as `regenerate`
  prints it, and compared with what's recorded, so the generator needn't be installed and no project
  code runs. `joinwright forget --all service` drops every run of a generator.
- `regenerate`'s error for a run that can't be repeated has the exact command.
- What only that run made is no longer joinwright's: `status` doesn't list it, and a later run finds
  it as it finds any file that was there before.

**A.** A command (chosen). **B.** Forget a run by itself once its generator is missing: a teammate who
hasn't installed a package would drop its records for everyone. **C.** A flag that skips broken runs:
it's needed again every time.

### 3. The conflict message covers both cases (D2b, D6c)

Without `identity`, joinwright doesn't know whether this run replaces the earlier one or is a setup of
its own, so the message says that. It names the earlier run and gives what to do in each case. It
doesn't fill in this run's flags in a `regenerate` command. See
[mockup 4](phase-10-mockups.md#4-a-generator-that-declares-nothing).

For `regenerate` with flags on a generator without `identity`:

- *Flags that are exactly a recorded run's options* repeat that run.
- *One recorded run:* any other flags change it.
- *Several:* it stops, since no flag can choose one. What works: add `identity` to the generator. Or,
  for a generator you can't change, `run` it with all its options (`--overwrite` if it stops on the
  earlier run's values), then `forget` the earlier run.

### 4. A generator sees what earlier runs made (D7b)

`ctx.read`, `ctx.exists` and `ctx.glob` all show the project as the earlier runs in the same
`regenerate` leave it. `read` and `exists` do already; `glob` looks at the disk, and gets the files
that are only in memory too. `[tool.joinwright.format]` is read from there before each run as well.
*Tested* with a second generator that globs for the first one's new file: the same result as by hand,
and with 0.1.0's `glob`, a different one.

So the result is that of repeating the runs by hand, in the same order, with these exceptions, which
the docs will name:

- *Code that reads the disk itself:* a generator that opens files through `ctx.project`, and a
  formatter's own configuration. If a run changes ruff's line length, files are formatted with the old
  one until the next run. That happens with a single `run` in 0.1.0 too, so it goes on the roadmap.
- *The order:* a generator that reads what a later run makes sees the version from before. The
  manifest doesn't record what a run reads.

### Smaller notes

- **D1, D9:** the authoring guide says not to change the default of an option in `identity`, and why.
- **D6:** `joinwright regenerate GENERATOR --help` says which options can't be set back to "not given",
  and that `run` with all the options does it.

---

## D1. The same setup, or a separate run?

`demo` and `demo --strict` are one setup whose option changed. `route --name users` and
`route --name invoices` are two. The manifest records both pairs in the same way, and only the
generator's author knows which is which.

- **A. The generator declares which options make a separate setup** (recommended). For `route`
  that's `name`; for `demo`, none. A run replaces the recorded run with the same generator and the
  same values for those options: it takes over that run's files and edits, and then ADR-0017's rules
  apply as they are. What's still as recorded is updated, and a hand edit stops the run.
  *Tested:* `demo` then `demo --strict` works without a flag; a value changed by hand still
  exits `3`; two routes stay apart.
  **The catch:** each generator has to declare it.
- **B. Any run of a generator may update what another run of it recorded**, with a warning, as for
  files today (F5). Nothing to declare. But two routes that disagree about a value would replace it
  in turn. Nor can it tell that `strict.txt` is no longer wanted, because `demo --strict` might be
  a separate run that still wants it. So gap 6 stays.
- **C. The person says so on the command line**, e.g. `run demo --strict --replace-run "demo"`. It
  works for every generator, but everyone has to know about it, every time.

With A, `regenerate` with an option (D6) also covers C's case: it says which run is being changed,
so it works for generators that declare nothing.

> **Decided:** A.

---

## D2. How it's declared, and the default

```python
@generator("demo", options=Options, identity=())           # one setup per project
@generator("route", options=Options, identity=("name",))   # one per name
```

- **a. A parameter of `@generator`** (recommended), with the names of options. A name that isn't an
  option is an error when the generator loads. **B.** In the option's metadata, next to `help`:
  `field(metadata={"identity": True})`. It's closer to the option, but "one setup per project" then
  has nowhere to be written.
- **b. Without it, runs stay separate, as today** (recommended), so no generator changes behavior
  when joinwright is upgraded. The conflict's message is corrected: it names the earlier run, and
  the command that changes it. **B.** Assume the *required* options are the identity. That's right
  for both examples, but wrong for a generator whose `name` has a default, and then one run would
  take over another's files with nobody having asked for it.
- **c. `new-generator` writes `identity=("name",)`** (recommended), with a comment, so new
  generators start with an answer.

A generator that uses `identity` needs `joinwright>=0.2`: 0.1.0 doesn't know the parameter.

> **Decided:** a, b and c as recommended, with the message from [point 3](#3-the-conflict-message-covers-both-cases-d2b-d6c).

---

## D3. Values shared by two setups

Two setups can set the same key, region or function. While they agree, both are recorded. When one
of them wants something else, files already have a rule (F5), and edits don't.

- **A. Give edits the rule files have** (recommended), while the value is still as recorded:
  - *Another setup of the same generator* recorded it: update it, with a warning that names that
    setup.
  - *Another generator* recorded it: conflict, exit `3`, naming that generator.
  - *With `--overwrite`*: replace it, and drop the other's record, so `status` is right again.
- **B. Always a conflict.** It's stricter, but then a new version of `route` that changes a shared
  value stops on every project with two routes.
- **C. Only fix the records**, and stay silent about the takeover.

A turns one case that passes silently today, with two generators, into a conflict. It goes in the
changelog under **Changed**.

> **Decided:** A, with [point 1](#1-a-shared-value-stays-with-the-run-that-holds-it-d3-d7c).

---

## D4. Options the new run leaves out

`project-kit --docs --ci` ran before. Now someone types `project-kit --lint`. With D1, that's the
same setup, so what about `docs` and `ci`?

- **A. The command says everything, as it does today** (recommended): what's left out is at its
  default. If an option that was set before is left out, a warning names it and gives the
  `regenerate` command that keeps it. Nothing is deleted either way, and `--dry-run` shows the
  change first.
- **B. Stop until each earlier option is given or turned off.** Safest, but tedious with 20
  options, and scripts that run a generator would start to fail.
- **C. Keep the recorded values.** Convenient, but the same command would then do different things
  in different projects, and `joinwright.run()` in Python too. Changing one option and keeping the
  rest is what `regenerate` is for.

> **Decided:** A.

---

## D5. What the new options no longer make

- **a. Warn once and mark it**, as ADR-0017 does after a generator upgrade (recommended). Because the
  run now takes over the earlier one's entries, `strict.txt` gets the missing warning. *Tested.*
  Removing files and settings stays on the roadmap.
- **b. If a marked entry is gone, forget it** (recommended). You removed what the warning told you
  about, so if the option is turned on again, the file is created again. *Tested.* **B.** Keep
  today's rule: it's skipped as "deleted by hand" until `--restore`. A file you delete while it's
  still wanted stays deleted, as today.
- **c. The ops that own nothing** (recommended: leave them as they are). `SetKey`, `ReplaceRegion`
  and `InsertInto` of a function or class name what they own, so they're updated in place.
  `AddImport`, `AppendToArray`, `AppendToList` and `InsertInto` of a statement don't: the new one is
  added, and the old one gets the "still in the file" warning. That's what an upgrade does today, and
  better than now, when there's no warning at all. **B.** Also replace a statement in place, which is
  on the roadmap and needs a way to remove one. `AddDependency` never changes a requirement that's
  there (ADR-0022).

> **Decided:** a, b and c as recommended.

---

## D6. The `regenerate` command

```console
$ joinwright regenerate                          # every recorded run
$ joinwright regenerate route                    # every recorded run of route
$ joinwright regenerate route --name users       # that setup
$ joinwright regenerate project-kit --lint       # with one option changed, the others as recorded
```

- **a. The generator's own flags change options** (recommended). There's no new syntax, and `--help`
  lists them. Options in `identity` choose the setup, the others change it. It takes `run`'s flags
  too (`--dry-run`, `--keep`, `--overwrite`, `--restore`, `--no-local`, …), so no generator option
  can clash with a new one. **B.** `--set lint=true`: clearer that something changes, but it needs
  its own rules for lists, `false` and quoting.
- **b. If a change could mean several runs, stop and list them** (recommended), exit `2`. That's
  `regenerate route --size 2` with two routes. **B.** Change them all.
- **c. For a generator without `identity`**, a flag changes its only recorded run (recommended), and
  with several it stops as in b.
- **d. Only on the command line for now** (recommended). A Python function can come when someone
  needs it; taking one back is harder (ADR-0029).

**Limits:** an option can't be set back to "not given" (`None`) or to an empty list this way, since
no flag says that; `run` with all the options does it. A setup can't be renamed either:
`--name accounts` is another setup.

> **Decided:** as recommended, with [point 3](#3-the-conflict-message-covers-both-cases-d2b-d6c) for generators without `identity`.

---

## D7. Order and failures

- **a. Order: a run that creates a file goes before the runs that edit it; otherwise by name and
  options** (recommended). All of that is in the manifest, so the order is the same everywhere.
  **B.** The order they first ran in: more faithful, but it isn't recorded, and would need a new
  format (D9).
- **b. All runs or none** (recommended), as for one run today: everything happens in memory first.
  Every run is tried, so the error lists all the problems at once, and nothing is written.
  `regenerate GENERATOR` gets on with the rest. *Tested:* several runs in one write. **B.** Write the
  runs that work and report the others. A project with one hand edit gets most of its updates, but
  may end up with half of a change that spans two generators.
- **c. Two runs that keep changing each other's output are a conflict** (recommended), naming both.
  The warnings of D3 are left out if the run they name is repeated too, and agrees.
- **d. A file one generator created and another edits.** Its creator's next run calls that a hand
  edit, in 0.1.0 too, so `regenerate` stops there. The manifest has only a hash of the file, so
  joinwright can't tell which part is whose. **A.** Say so in the message, naming the other run, and
  tell authors to use `CreateOnce` for files that others will edit (recommended). **B.** Make the
  edits again on the new file. It's the right answer in the end, but it needs the earlier text, like
  the 3-way merge on the roadmap. One part comes now: with `--overwrite`, the file is replaced and
  the later runs' edits are made again. *Tested:* without that, they're lost as "removed by hand".

> **Decided:** a, b and d as recommended. c is replaced by [point 1](#1-a-shared-value-stays-with-the-run-that-holds-it-d3-d7c), and b has [point 4](#4-a-generator-sees-what-earlier-runs-made-d7b).

---

## D8. Runs that can't be repeated

| Case | Recommendation |
|---|---|
| The generator isn't installed, or `--no-local` leaves it out | Error, naming the run and what's missing |
| A recorded option was renamed or removed, or its value isn't valid any more | Error, naming the option and showing the recorded options, to run it once with `run` |
| The generator has a new required option | Error, with the flag to add: `regenerate route --owner …` |
| Everything the run made is marked as no longer generated | Skipped, with a note |
| Several recorded runs are the same setup, from before the generator had `identity` | Error listing them: joinwright can't know which one is current. One `run` with the right options replaces them all. *Tested* |

- **A. As in the table** (recommended). An error here is one of D7b's: it stops everything, exit
  `1`. A recorded option is never dropped silently, since the result would differ from what was
  asked for.
- **B. Leave out what can't be repeated, with a warning.** `regenerate` always does something, but
  in CI nobody sees that half of it didn't run.

A generator can't say that an option was renamed. If that turns out to be common, it goes on the
roadmap.

A default that changed isn't an error: options at their default aren't recorded (ADR-0016), so
`regenerate` uses the new one. The guide will say so.

> **Decided:** A, with [`joinwright forget`](#2-joinwright-forget-drops-a-recorded-run-d7b-d8).

---

## D9. The manifest

- **A. No change** (recommended). The runs to repeat are read from the entries, which already have
  the generator and its options. Identity is worked out from the generator when it runs, so it isn't
  recorded. Projects made with 0.1.0 work as they are, and a teammate still on 0.1.0 can read the
  manifest.
  **The catch:** a run that recorded nothing can't be repeated, such as one with only `CreateOnce`.
  The docs will say so. That's mostly right: `adr` shouldn't create its records again.
- **B. A `[[runs]]` table**, with every run and its order. `CreateOnce` runs would be found, and D7a
  could follow the real order. But it needs `version = 2`, so everyone in a team has to upgrade at
  once (ADR-0029), and each decision record would add an entry that no one wants repeated.

With both, a repeated run creates its deleted `CreateOnce` files again, as `run` does today
(ADR-0024). `--dry-run` shows it.

> **Decided:** A.

---

## D10. Checkpoints and version

- **a. Three PRs** (recommended):
  1. **`(1/3)`**: this brief, the mockups and the roadmap, no code. The answers become ADRs here.
  2. **`(2/3)`**: changing an option (D1 to D5).
  3. **`(3/3)`**: `regenerate` (D6 to D9), the authoring guide and the showcase.
- **b. Try it on `project-kit` before (3/3) merges** (recommended): it's what the gaps came from.
  You, or the agent working there, add `identity=()`, change an option and run `regenerate` on a
  project made with 0.1.0.
- **c. Release it as 0.2.0** (recommended). Nothing public is removed, but D3 and D5 change what a
  run does, and generators need a version to depend on.

> **Decided:** as recommended, with the trial on `project-kit` before (3/3) merges.
