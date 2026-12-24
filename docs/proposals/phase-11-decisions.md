# Phase 11 decisions brief

**Status:** waiting for the maintainer's answers. They become ADRs, and this file is deleted before
this PR merges. The commands and their output are in [`phase-11-mockups.md`](phase-11-mockups.md).

0.2.0 repeats runs safely, but it leaves things behind. When a generator changes a line, the old one
stays next to the new one, and a feature that's turned off stays in the project until someone deletes
it by hand. `project-kit`'s README says exactly that: "joinwright lists them, and you remove them."
Nor can CI tell whether generated code is up to date. This phase fixes these three, and it's meant to
be 0.3.0.

| # | Decision | Recommendation |
|---|---|---|
| [D1](#d1-who-removes-whats-no-longer-generated) | Who removes what's no longer generated | A command of its own, `joinwright prune`; a run never does |
| [D2](#d2-what-was-there-before-joinwright) | Lines that were there before joinwright | Record that, and never remove them |
| [D3](#d3-what-prune-leaves-alone) | What `prune` leaves alone | Hand edits, dependencies, and imports still in use |
| [D4](#d4-what-a-removal-leaves-behind) | Empty tables, functions and folders | Remove only what's recorded, and empty folders |
| [D5](#d5-when-a-new-statement-replaces-the-old-one) | When a new statement replaces the old one | If both are about the same thing |
| [D6](#d6-checks-for-ci-and-pre-commit) | Checks for CI and pre-commit | `status --check` and `regenerate --check` |
| [D7](#d7-three-small-fixes) | Import that changes a name, YAML anchor, concurrent changes | Conflict; keep it; stop |
| [D8](#d8-whats-left-out) | What's left out | 3-way merge, and delete and move ops |
| [D9](#d9-checkpoints-and-version) | Split and version | Four PRs, released as 0.3.0 |

The ones that most need your judgment are **D1**, **D2** (it can change the manifest's version) and
**D5**.

## What was checked

Run against 0.2.0:

| Found | Where it goes |
|---|---|
| A changed statement is added next to the old one: `app.include_router(users.router)` is then registered twice, and `settings = Settings()` assigned twice. TypeScript already updates a `const` in place, like a function, but not a call. | D5 |
| **The warning can be wrong.** `import os` was in the file before, and in use. A generator that also wanted it, and then didn't, gives "no longer generated …, but it's still in the file; remove it". The manifest records a line that was already there exactly like one joinwright wrote. | D2 |
| Deleting a YAML key with ruamel.yaml also deletes the blank line and comment of the *next* key: the bug ADR-0020 fixed for replacing. | D4 |
| `from b import x` after `from a import x` changes what `x` means, without a warning. So does an import above a function `x`, which hides it. In TypeScript, two imports of `x` are a conflict. | D7 |
| A file saved in an editor while joinwright runs is overwritten without a word. With a formatter configured, that window is as long as the formatter takes. | D7 |
| `regenerate --dry-run` exits `0` whether or not something would change. | D6 |

The rules in D1, D3, D4 and D5 were tried in a throwaway prototype outside the repository, about 150
lines on top of 0.2.0, for Python and TOML. "Tested" below means that. TypeScript, JSON, YAML and
regions weren't tried, and neither was D2.

---

## D1. Who removes what's no longer generated?

- **A. A command, `joinwright prune`** (recommended). It removes what's marked as no longer generated,
  if it's still exactly as joinwright wrote it, and lists the rest. `--dry-run` shows the diff.
  - `run` and `regenerate` keep warning, and the warning names the command.
  - Like `status` and `forget`, it reads the manifest and runs no project code. So it works on
    leftovers from 0.1.0 and 0.2.0, and when the generator is gone.
  - `joinwright prune PATH…` limits it to those files. `--keep PATH` leaves a file as it is, and it's
    then yours: its record goes.
  - *Tested:* turn a feature off, prune, turn it on again: no flag needed.
- **B. `run` and `regenerate` remove it by themselves.** One step less. But an option left out by
  mistake (ADR-0030 only warns) then deletes files, and today "nothing is deleted" is what makes that
  warning enough.
- **C. A flag, `regenerate --prune`.** A new flag of `run` or `regenerate` can clash with a generator's
  option, so ADR-0029 counts it as breaking.

**The catch with A:** updating a project takes two commands.

> **Your answer:**

---

## D2. What was there before joinwright

If a line, value or file that a run wants is already there, the run records it as its own (rows F2 and
E2 of ADR-0017). For updating that's fine. For removing, it means `prune` could delete a setting the
project had before.

- **A. Record it** (recommended): an entry that no run wrote gets `adopted = true`. When it's no longer
  generated, its record is dropped, without a warning, and it stays in the project.
  - A new field raises the manifest's `version` (ADR-0029), and then everyone in a team has to
    upgrade. To keep that rare, joinwright writes `version = 2` only if there's such an entry, and
    `version = 1` otherwise. 0.2.0 reads the second, and says to upgrade for the first.
  - **The catch:** entries from 0.1.0 and 0.2.0 don't say. `prune` treats them as joinwright's, and the
    guide says to look at `--dry-run` first.
- **B. No new field.** `prune` lists everything it removes, and you're expected to look. Simpler, and
  no one has to upgrade, but it breaks "joinwright never removes what it didn't make" for good.
- **C. Always write `version = 2`**, so that later versions can tell old entries from new ones. The
  most exact, but every team has to upgrade at once, also those with nothing to gain.

> **Your answer:**

---

## D3. What `prune` leaves alone

- **a. Anything changed by hand** (recommended), files and edits. There's no flag to delete them
  anyway: that's `rm`, or an editor.
- **b. An import whose name is still used in the file** (recommended). *Tested* on `import os`.
- **c. Dependencies** (recommended). Nothing tells joinwright whether your own code now uses `httpx`.
- **d. What another recorded run still makes** (recommended). Only this run's record goes.
- **e. After `prune`, what it left is yours** (recommended). It's listed once with the reason, and its
  record goes, so it isn't listed every time. **B.** Keep the record, and remove the import later, when
  nothing uses it. But then there's no way to say "I'm keeping this".

`prune` can't see whether other files use a function or module it removes. Your tests and type checker
do that, and `--dry-run` and Git are the way back.

> **Your answer:**

---

## D4. What a removal leaves behind

- **a. Tables and mappings stay, even if they're empty** (recommended): `[tool.extra]` without keys, or
  `{}` in YAML and JSON. Removing the parent can change what a file means: in a GitHub workflow,
  `workflow_dispatch: {}` turns a trigger on. **B.** Remove them too. Then turning a feature on and off
  gives no diff at all, but joinwright doesn't know whether it made the table.
- **b. A function or class whose body becomes empty gets `pass`** (recommended). *Tested.*
- **c. A region goes with its markers** (recommended), since a run adds them again if it needs to.
- **d. Folders that become empty go** (recommended). Git doesn't track them, but Python can still import
  an empty folder. *Tested.*
- **e. Comments stay** (recommended), apart from one at the end of a removed line. A comment above may
  be about more than that line. In YAML the next key's comment has to be protected, as in ADR-0020.

> **Your answer:**

---

## D5. When a new statement replaces the old one

A record has the old code, but nothing says that `app.include_router(x, prefix="/v1")` is the new
version of `app.include_router(x)`, and not one more line.

- **A. Replace it if both are about the same thing** (recommended). The old one has to be exactly as
  recorded, in the same place (file, op, anchor and position), and no longer generated. "The same
  thing" is:

  | Op | About the same thing if both |
  |---|---|
  | `InsertInto` of a statement | assign the same name, or call the same function with the same first argument |
  | `AddImport` | bind the same names (`x` from `a`, then from `b`) |
  | `AppendToArray` of a requirement | are for the same package (`ruff>=0.1`, `ruff>=0.5`) |
  | Anything else in `InsertInto`, `AppendToArray` and `AppendToList` | are the only old and the only new one in that place |

  - It's written where the old one was, and a comment at the end of the line stays. *Tested,* also with
    three routers changing at once and with two setups.
  - If more than one could match, or the names differ (`add_middleware(Cors)`, then
    `add_middleware(Metrics)`), it does what it does today: adds the new one and warns. `prune` then
    removes the old one.
  - Another setup of the same generator has the old statement too: replaced, with a warning, as for a
    shared value (ADR-0030). Another generator has it: the new one is added next to it. *Tested* for
    two setups: without this, the statement moved to the end of the file.
  - The last row doesn't apply to what was there before joinwright (D2).
  - Projects that already have both versions, from 0.2.0 or before, aren't repaired by a run. The old one is
    recorded as no longer generated, so `prune` removes it.
- **B. Only "the only old and the only new one"**, for every statement, as the roadmap has it. Simpler
  to explain, but it does nothing for a generator that adds three routers, and it replaces `Cors` with
  `Metrics`, which is a removal nobody asked for (D1).
- **C. The generator names its statements**: `InsertInto(..., id="router")`. Exact, but every author has
  to do it before the first release that needs it, and the manifest needs a new field.

**The catch with A:** it's a rule people have to know about, so the guide needs that table. C can still
be added later, for what A doesn't recognize.

> **Your answer:**

---

## D6. Checks for CI and pre-commit

They answer different questions, so there are two:

| | `joinwright status --check` | `joinwright regenerate --check` |
|---|---|---|
| Asks | Did someone change generated code by hand? | Is the project what its generators make now? |
| Runs generators | No | Yes, so they have to be installed |
| For | pre-commit | CI |
| Fails with | `3` | `1` if a file would change; as today if a run can't be repeated |

- **a. Both, as above** (recommended). `--check` writes nothing.
- **b. `regenerate --check` goes before the generator's name** (recommended), like `forget`'s flags, so
  it can't clash with a generator's option.
- **c. `status --check` fails for** *changed by hand*, for something removed that no run has noted yet,
  and for whatever `status` can't check, since a check that skips things would be misleading
  (recommended). It passes for what's marked as removed or as no longer generated.
- **d. A pre-commit hook in this repository**, `joinwright-status` (recommended). pre-commit installs it
  on its own, without the generators, which `status` doesn't need. For YAML and TypeScript edits, the
  project adds `additional_dependencies: ["joinwright[yaml]"]`; without it the check fails and says so.

**The catch:** a change kept on purpose with `--keep` stays "changed by hand", so the hook fails on
every commit. The hook is for teams that don't want hand edits at all. Accepting one for good comes
with the 3-way merge.

> **Your answer:**

---

## D7. Three small fixes

- **a. An import that changes what a name means is a conflict** (recommended), exit `3`, in Python as it
  is in TypeScript, if the name is already imported from somewhere else or defined at the top level of
  the file. `--overwrite` can't fix it, and the message says so. An import the run made itself is
  replaced (D5). **B.** Only a warning: nothing that works today stops, but the file is then already
  wrong.
- **b. A YAML anchor that loses its last use stays** (recommended). *Tested:* ruamel.yaml has a setting
  for it.
- **c. If a file changed on disk since joinwright read it, stop** (recommended), exit `1`, with nothing
  written: "app/main.py changed while joinwright was running. Run it again." That includes the manifest,
  so two runs at once are caught too. It's checked right before writing. A moment too short to close
  without locks remains.

> **Your answer:**

---

## D8. What's left out

- **a. 3-way merge** (recommended: a release of its own). It needs the text as it was generated, which
  the manifest doesn't have, so it's a bigger format change than D2. "Generated files that other
  generators edit" and "accept this change" go with it.
- **b. `DeleteFile` and `MoveFile` ops** (recommended: leave them on the roadmap). `prune` covers what a
  generator itself made. Deleting or moving *your* files is a different promise, and nobody has asked for
  it. A generator that renames its output creates the new file, and `prune` removes the old one.
- **c. A Python function for `prune`** (recommended: not yet), as for `regenerate`.

> **Your answer:**

---

## D9. Checkpoints and version

- **a. Four PRs** (recommended):
  1. **`(1/4)`**: this brief and the mockups, no code. The answers become ADRs here.
  2. **`(2/4)`**: `prune` (D1 to D4), with the YAML anchor. First, because `project-kit` gains most from it,
     and D5 needs its way to remove a statement.
  3. **`(3/4)`**: replacing statements, and the import conflict (D5, D7a).
  4. **`(4/4)`**: the checks, concurrent changes, the guide and the showcase (D6, D7c).
- **b. Try it on `project-kit` before (4/4) merges** (recommended): turn an option off, `prune`, turn it
  on again, and add `regenerate --check` to the CI of a project made with it.
- **c. Release it as 0.3.0** (recommended). D7a stops runs that pass today, and D2 can raise the
  manifest's version, which only a minor release may do.

> **Your answer:**
