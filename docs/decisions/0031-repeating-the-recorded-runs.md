# 0031: Repeating the recorded runs

- **Status:** Accepted (maintainer decisions in PR #31)
- **Date:** 2026-12-23
- **Phase:** 10
- **Extended by:** [ADR-0032](0032-removing-whats-no-longer-generated.md) (`forget --prune`);
  [ADR-0035](0035-checks-for-ci-and-pre-commit.md) (`regenerate --check`)

## Context

After a generator improves, updating a project means finding the old options in the manifest and typing
them again. The manifest has what's needed to do that with one command. The hard cases are runs that
disagree, runs that can't be repeated any more, and runs that depend on each other.

## Decision

### `joinwright regenerate [GENERATOR] [its flags]`

- Without a generator it repeats every recorded run, with the options as recorded.
- **The generator's flags change options.** Those in `identity`
  ([ADR-0030](0030-changing-the-options-of-an-earlier-run.md)) choose the setup, the others change it.
  If that could mean several setups, it stops and lists them, exit `2`.
- **Without `identity`:** flags that are exactly a recorded run's options repeat that run. If there's
  only one recorded run, other flags change it. With several, it stops, since no flag can choose one.
  The way out is to add `identity`, or to `run` the generator with all its options and `forget` the
  old run.
- It takes `run`'s flags, and no others, so a generator's option can't clash with a new one.
- An option can't be set back to "not given" (`None`) or an empty list, as no flag says that.
  `regenerate GENERATOR --help` says so for the options it applies to; `run` with all the options
  does it.
- It lists the runs that changed something or failed, and counts the rest. There's no Python function
  yet.

### Order, and all or none

- A run that creates a file goes before the runs that edit it; otherwise by generator and options, as
  the manifest sorts them.
- **Everything happens in memory, and is written once**, or not at all. Every run is tried, so the
  error lists all the problems. Exit `3` if they're all hand edits and conflicts, otherwise `1`.
- Two runs can each edit a file that the other one creates. Then the first in the manifest's order goes
  first, so the order is the same every time, and edits that the second one wiped are made again at the
  end. *(Added while implementing.)*
- With `--overwrite`, if a run replaces a file, the later runs' edits to it are made again.
- A generated file that another run edits is still a hand edit for the run that created it, as in
  0.1.0. The message names the other run. Authors use `CreateOnce` for files that others will edit.

### A shared value stays with the run that holds it

Two runs can want different things for the same file or value. `run` accepts that, and the last one is
recorded for it: it **holds** the value.

- `regenerate` leaves the value to the run that holds it. Another recorded run skips it, without a
  warning, and updates the rest of its output. This applies whichever runs are repeated, and between
  two generators.
- Changing an option on the command line is a new wish, so ADR-0030's rules apply, as for `run`.
- If the holder no longer makes it, the other run gets it in the same `regenerate`. If in the end both
  want the same, both are recorded.
- If runs that hold it together come to disagree, ADR-0030's rule applies once, and the last one holds
  it from then on.

A run that lost a value can want it again, for example because its holder stopped making it, or since the
holder now sets the same. The next `regenerate` then gives it the value, or records both, once.
*(Clarified while implementing.)*

So repeating runs that disagree changes nothing, and never undoes the user's last `run`.

### Runs that can't be repeated

| Case | What happens |
|---|---|
| The generator isn't there (not installed, or left out by `--no-local`) | Error, with the `forget` command. For `--no-local`, it says to run without it instead |
| A recorded option is gone, or its value isn't valid | Error with the recorded options: run it once with `run`. Without `identity`, also `forget` the old run |
| There's a new required option | Error, naming the flag to add |
| Everything the run made is marked as no longer generated | Skipped, and counted |
| Several recorded runs are one setup, from before the generator had `identity` | Error listing them: one `run` replaces them all |

A recorded option is never dropped silently.

### `joinwright forget` drops a recorded run

`joinwright forget service --name billing` removes that run from the manifest, and changes no other
file. `joinwright forget --all service` does it for every run of a generator.

- The run is written as `regenerate` prints it, and compared with the recorded ones. The generator
  needn't be installed, and no project code runs.
- joinwright's own flags (`--all`, `--project`) go before the generator's name, so they can't clash
  with its options.
- An entry that other runs share stays, for them. What only this run made is no longer joinwright's:
  `status` doesn't list it, and a later run treats it as it does any file that was there before.
- If no recorded run matches, it lists that generator's runs, exit `2`.

### What a generator sees

- `ctx.read`, `ctx.exists` and `ctx.glob` show the project as the earlier runs in the same `regenerate`
  leave it, new files included. `[tool.joinwright.format]` is read from there before each run too.
- The result is that of repeating the runs by hand, in the same order, with three exceptions: runs that
  disagree about a shared value, which by hand would replace it in turn; code that reads the disk
  itself (a generator that opens files through `ctx.project`, and a formatter's own configuration); and
  a run that updates another generator's code or templates (see the consequences).

### The manifest's format doesn't change

The runs are read from its entries.

## Alternatives considered

- **For a shared value: the last run in the order wins**, which would undo the user's last `run`; or
  **a conflict**, which would block `regenerate` in a state that `run` accepted.
- **Forget a run by itself once its generator is missing.** A teammate who hasn't installed a package
  would drop its records for everyone.
- **A flag that skips runs that fail**, instead of `forget`. It's needed again every time.
- **`--set name=value`** instead of the generator's flags. It needs its own rules for lists, `false`
  and quoting.
- **Write the runs that work.** That may leave half of a change that spans two generators.
- **Write to disk after each run**, so that everything sees the files. Then a failure has to be undone,
  and a dry run can't work.
- **A `[[runs]]` table** with every run and its order. It needs a new manifest version, so a whole team
  has to upgrade at once, and `adr` would add an entry per decision that no one wants repeated.

## Consequences

- A run that holds nothing isn't recorded, so it isn't repeated: one with only `CreateOnce`
  ([ADR-0024](0024-create-once.md)), or one whose every file another run took over. The docs say so. A
  repeated run does create its deleted `CreateOnce` files again, as `run` does.
- If a run changes a formatter's configuration, such as ruff's line length, the files it writes are
  formatted with the old one until the next run. A single `run` does that in 0.1.0 too (roadmap).
- A generator that reads what a later run makes sees the version from before, since the manifest
  doesn't record what a run reads. Repeating the runs again picks it up.
- If a run updates another generator's code or templates in `.joinwright/generators/`, that generator's
  new code is only used by the next `regenerate`, whatever the order: both are read from disk, and
  everything is written at the end. *(Added after the trial on `project-kit`.)*
- Options with a changed default get the new one, since defaults aren't recorded.
