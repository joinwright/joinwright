# 0030: Changing the options of an earlier run

- **Status:** Accepted (maintainer decisions in PR #31)
- **Date:** 2026-12-23
- **Phase:** 10
- **Extended by:** [ADR-0034](0034-when-a-changed-statement-replaces-the-old-one.md) (statements, imports and
  requirements are replaced too); [ADR-0038](0038-updating-a-packages-operations-in-place.md) (packages'
  operations)

## Context

The manifest records each run by its generator and options ([ADR-0016](0016-manifest-format.md)), and
a run looks only at entries with exactly its own ([ADR-0017](0017-regeneration-rules.md)). So
`demo --strict` after `demo` stops at a value that `demo` set, and says joinwright didn't set it. The
files it no longer makes get no warning. But `route --name users` and `route --name invoices` look the
same in the manifest, and those must stay apart. Only the generator's author knows which is which.

## Decision

### The generator declares what makes a separate setup

```python
@generator("demo", options=Options, identity=())  # one setup per project
@generator("route", options=Options, identity=("name",))  # one per name
```

- **`identity`** names options. A name that isn't an option is a `GeneratorDefinitionError`. An option
  that isn't recorded counts as its default.
- **A run replaces the recorded runs of the same setup:** the same generator, with the same values for
  those options. It takes over their files and edits, marks included, and ADR-0017's rules then apply
  as they are: what's still as recorded is updated, and a hand edit stops the run. If several records
  are for the same place, the one that matches the file counts.
- **Without `identity`, runs stay separate**, as in 0.1.0. A conflict with an earlier run's value names
  that run. joinwright can't tell whether this run replaces it or is a setup of its own, so the message
  gives what to do in each case, and doesn't put this run's flags in a `regenerate` command: that
  could turn one setup into another.
- `new-generator` writes `identity=("name",)`, with a comment.

### Values that two setups share

While the value is still as recorded, edits follow the rule files have (F5):

- recorded by another setup of the same generator: updated, with a warning naming that setup. Without
  `identity` it's a conflict, as above;
- recorded by another generator: a conflict, exit `3`, naming it;
- with `--overwrite`: replaced.

Whoever wrote the value is then the only one recorded for it, so `status` doesn't call joinwright's
own change "changed by hand". Two runs that agree are both recorded, as before.

### Options left out, and what's no longer made

- **`run` means exactly the options given.** One that was set before and is now left out goes back to
  its default, with a warning that names it and points to `regenerate`
  ([ADR-0031](0031-repeating-the-recorded-runs.md)). Giving the default (`--no-strict`) doesn't warn.
- **What the new options no longer make** gets ADR-0017's warning, once. For a file it now says to
  remove it if you don't need it.
- **If something marked as no longer generated is gone, its record goes too**, so if the option is
  turned on again, it's made again. This narrows F8 and E6: only what the run still makes counts as
  removed by hand.
- **`SetKey`, `ReplaceRegion` and `InsertInto` of a function or class** name what they own, so they're
  updated in place. `AddImport`, `AppendToArray`, `AppendToList` and `InsertInto` of a statement don't:
  the new one is added, with a warning about the old one, as after an upgrade. `AddDependency` never
  changes a requirement ([ADR-0022](0022-add-dependency.md)).

### The manifest's format doesn't change

Identity comes from the generator when it runs, and isn't recorded. Manifests from 0.1.0 work as they
are, and 0.1.0 can read the new ones.

## Alternatives considered

- **Any run may update what another run of its generator recorded.** Nothing to declare, but two
  routes would replace each other's values, and nobody could tell that `strict.txt` isn't wanted.
- **Say it on the command line each time.** Everyone would have to know about it, every time.
- **Take the required options as the identity.** Wrong for a `name` with a default, and one run would
  then take over another's files without anyone having asked.
- **Keep the recorded value of an option that's left out.** The same command would do different things
  in different projects.
- **Always a conflict for a shared value.** A generator upgrade would stop on every project with two
  setups.

## Consequences

- Each generator has to declare its identity to get this, and then needs `joinwright>=0.2`.
- Options at their default aren't recorded, so changing the default of an option in `identity` turns
  an old setup into another one. The authoring guide says not to.
- A value shared by two generators that silently changed hands in 0.1.0 is now a conflict. That goes
  under **Changed** in the changelog, and the release is 0.2.0.
- Removing files and settings that are no longer wanted stays on the roadmap.
