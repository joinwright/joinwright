# 0003: Templates belong to the plan

- **Status:** Accepted (maintainer review of PR #4)
- **Date:** 2026-12-07
- **Phase:** 1

## Context

`ops.Render("router.py.j2", "app/routes/x.py", name=...)` names a template, but ops are
data only and don't say where templates live. Design §10 says templates sit next to the
generator's module. In Phase 1 there are no generators yet, but the engine still has to
find templates. Something has to carry the template location from the generator to the
engine.

## Decision

A `Plan` carries an optional `templates: Templates` (keyword-only). `Templates` wraps a
Jinja2 loader and is created with `Templates.from_directory(path)` or
`Templates.from_package(package, path="templates")`. A plan with a `Render` op but no
`templates` fails with a `PlanError` before anything is written.

```python
plan = Plan(
    [ops.Render("router.py.j2", "app/routes/invoices.py", name="invoices")],
    templates=Templates.from_package("my_generators"),
)
```

In Phase 2 the `@generator` decorator will fill in `templates` from the generator's
`templates/` directory when the plan doesn't set it, so most generator authors never write
it.

## Alternatives considered

- **Pass templates to `execute(plan, project, templates=...)`.** This keeps `Plan` smaller,
  but then the caller of `execute` (the CLI or `joinwright.run`) has to know where a
  generator's templates are, and a plan isn't self-contained: you can't execute it without
  information that isn't in it.
- **A template location on each `Render` op** (e.g. `Render(templates / "x.j2", ...)`). This is
  the most flexible and suits plan composition (a plan mixing ops from two generators), but
  it makes the common case noisier for every op. It can be added later as an optional
  per-op override without breaking this design.
- **A global template search path.** Name clashes between generators and hidden coupling.
  Rejected.

## Consequences

- A plan contains everything needed to execute it.
- Plan composition (roadmap) will need a rule for merging plans with different
  `templates`. The per-op override above is the likely answer.
- `Templates` is part of the public API.
