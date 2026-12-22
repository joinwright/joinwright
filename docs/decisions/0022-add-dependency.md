# 0022: `AddDependency`: a requirement compared by package name

- **Status:** Accepted (maintainer review of PR #19)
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
- **It doesn't make `pyproject.toml` invalid.** A list under `project` isn't added to if
  there's no `[project]` table (one needs at least a name; a Poetry project may have none),
  or if `project.dynamic` lists `dependencies` or `optional-dependencies`, which are then
  defined elsewhere. The op is left out **with a warning**, and the rest of the plan goes
  ahead: these projects are fine as they are, and may depend on the package already, where
  joinwright doesn't look. The backend raises `NotApplicableError`, which the engine turns
  into the warning; other backends can use it too.
  - **It warns on every run.** Nothing is recorded, as nothing was done, so if the list can
    be added to later, a run adds the package. Warning once would need a record of the
    omission, and most runs of a generator have new options anyway, so they'd warn again.
  - `[dependency-groups]` is valid without `[project]`, so it's created. `AppendToArray` is
    generic and doesn't check any of this.
- **`key`** covers `dependency-groups.dev` and `project.optional-dependencies.<extra>`.
- **In the manifest** it's recorded like `AppendToArray`, and identified by its package. So
  a generator that later asks for another version updates its record without a warning, a
  version changed by hand isn't a hand edit, and a package removed by hand isn't put back.
  If the list becomes one it can't add to, the record stays and the run warns as above.
- **Messages and `status` name the package** (`fastapi in project.dependencies`), since the
  project's requirement may not be the recorded one. The "no longer generated" warning
  suggests removing the entry only if it's exactly the recorded requirement.
- **It takes over from `AppendToArray`.** When a generator moves from one to the other, the
  old record for the same list and package becomes the new op's, so there's no warning
  about an entry the new op relies on.
- **TOML only.** It's the TOML backend that supports it, so on another file type it's an
  `UnsupportedOperationError`.

The name is found with a regular expression, not the `packaging` library: only the name
matters, and it isn't worth a runtime dependency. The requirement's shape is checked the
same way when the op is made: slips such as `idna=3`, `fastapi>=`, `fastapi[` or a line
break are a `PlanError`. It isn't a full PEP 508 check: a version, URL or marker can still
be wrong.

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

- **Stop with a `ConflictError`** where the result would be invalid. Tried in review: it
  blocked the whole generator on Poetry and `dynamic` projects, even ones that already had
  the package, with no way out.

## Consequences

- A generator adds a dependency in one line, and re-runs stay silent.
- A generated file may need a newer version than the project has; joinwright doesn't say so.
