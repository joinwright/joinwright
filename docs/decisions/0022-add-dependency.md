# 0022: `AddDependency`: a requirement compared by package name

- **Status:** Proposed
- **Date:** 2026-12-22
- **Phase:** 6

## Context

The first real generator, `fastapi-router`, needs `fastapi` in the project's dependencies.
`AppendToArray` compares whole values (ADR-0019), so it adds a second entry next to
`fastapi[standard]>=0.115`. The generator could read `pyproject.toml` and leave the op out
if the package is there. But after its first run the package is there *because of* that
run, so the second run leaves the op out too, and warns that the entry is "no longer
generated" (ADR-0017). Getting it right means leaving the op out only for a requirement
different from the generator's own, which nobody would guess.

The maintainer chose to add an op rather than document the pattern. This records its shape.

## Decision

`AddDependency(path, requirement, *, key="project.dependencies")`, exported from
`joinwright.ops`.

- **It's there if the list has any requirement for the package.** Names are compared as
  PEP 503 normalizes them; extras, versions, URLs and markers are ignored. Entries that
  aren't requirements (`{include-group = "test"}`) are skipped.
- **A requirement that's there is never changed**, even one that asks for less than the
  generator does, or that joinwright added. The project owns its versions.
- **Otherwise it's `AppendToArray`**: a missing list is created, the layout is kept, and
  something that isn't an array is a `ConflictError`.
- **`key`** covers `dependency-groups.dev` and `project.optional-dependencies.<extra>`.
- **In the manifest** it's recorded like `AppendToArray`, and identified by its package. So
  a generator that later asks for another version updates its record without a warning, a
  version changed by hand isn't a hand edit, and a package removed by hand isn't put back.
- **TOML only.** It's the TOML backend that supports it, so on another file type it's an
  `UnsupportedOperationError`.

The name is found with a regular expression, not the `packaging` library: only the name
matters, and it isn't worth a runtime dependency. Text with no valid name, or with
something else after it, is a `PlanError`; the rest of the requirement isn't checked.

## Alternatives considered

- **Leave it to generators**, with the pattern in the authoring guide. Every author would
  have to know the trick.
- **A `match=` argument on `AppendToArray`.** More general, but a function can't be recorded
  in the manifest, and nothing else needs it yet.
- **Raise the version if the project's is too old.** Needs version logic, and changes a
  choice the project made.
- **Support `package.json`.** Its dependencies are an object of names, where `SetKey`
  already works by name; whether a different version should be a conflict is a separate
  question (roadmap).

## Consequences

- A generator adds a dependency in one line, and re-runs stay silent.
- A generated file may need a newer version than the project has; joinwright doesn't say so.
