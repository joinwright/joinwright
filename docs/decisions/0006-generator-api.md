# 0006: The generator API

- **Status:** Accepted (maintainer decision in PR #5, D2, D3 and D10)
- **Date:** 2026-12-07
- **Phase:** 2

## Context

The design described a generator as `fn(opts, ctx) -> Plan` registered by name, but never
defined `ctx`, how registration works, or the Python equivalent of `joinwright run`.
Generators are meant to be pure: no I/O besides reading through the context.

## Decision

**Defining a generator.** `@generator(name, options=OptionsClass, description=...)` turns a
function into a `Generator` object holding the name, description, options class,
templates and the function. Calling the object calls the function, so it stays easy to
test. There is **no global registry**: discovery collects `Generator` objects
([0008](0008-generator-discovery.md)).

```python
@generator("license", options=LicenseOptions, description="Add a LICENSE file.")
def license_file(opts: LicenseOptions, ctx: Context) -> Plan: ...
```

- **Names** are lowercase kebab-case (`[a-z][a-z0-9-]*`), checked when the decorator runs.
  There is no `package:name` namespacing; plugins pick distinctive names.
- **Signature** is always `(opts, ctx)`. If `options=` is left out, `opts` is an empty
  options object.
- **Return value** is a `Plan`, or a list of operations that is wrapped in one.
- **Templates.** If the plan doesn't set `templates`
  ([0003](0003-templates-belong-to-the-plan.md)), the decorator uses the `templates/`
  directory next to the generator's module: the Python file the function is defined in,
  found from its `__module__`. Generators whose modules share a directory share that
  `templates/` folder; subfolders keep groups apart. `@generator(..., templates=...)`
  overrides the default.

**The context** is read-only:

```python
class Context:
    project: Path  # the resolved project root
    generator: str  # the name being run

    def read(self, path: str) -> str | None: ...  # same view as the engine: \n endings
    def exists(self, path: str) -> bool: ...
    def glob(self, pattern: str) -> list[str]: ...  # project-relative paths, sorted
```

Reads go through the same `Workspace` as the engine, so path rules and symlink handling are
identical, and reads can later be recorded for watch mode or partial runs (roadmap).

**From Python:**

```python
result = joinwright.run(
    "license", project=".", options={"holder": "Ada Lovelace", "year": 2026}, dry_run=True
)
```

`options` is a mapping of field names to typed values (no string parsing) or an instance of
the options class; missing required fields and unknown names are errors. `dry_run` has no
default. Discovery is the same as the CLI's.

## Alternatives considered

- **No context; generators read files with `pathlib`.** Simpler, but reads bypass the path
  rules and can't be tracked or faked in tests.
- **A signature that depends on whether there are options.** Less uniform for tools and
  docs.
- **Always return a `Plan`.** More ceremony for the common case.
- **`templates/<generator-name>/` per generator.** Separates templates automatically, but
  generators can't share one without reaching into another's folder.
- **A global registry filled by the decorator on import.** Import side effects make tests
  order-dependent and hide where a generator came from.

## Consequences

- `Generator`, `generator`, `Context` and `run` join the public API.
- `Context` must stay small; anything added to it is API.

## Implementation notes (Phase 2 (2/4))

Details settled while building it:

- **Names** must match `[a-z][a-z0-9]*(-[a-z0-9]+)*`: like the rule above, but with no
  leading, trailing or doubled hyphens.
- **Description** defaults to the first paragraph of the function's docstring.
- **Return value:** a list or a tuple of operations is wrapped in a `Plan`. If a plan uses
  `Render` and no templates are available, calling the generator raises `PlanError` naming
  the `templates/` directory to create.
- **`Context.glob(pattern)`** matches files on disk (not files the plan is about to
  create), skips directories and files whose real path is outside the project, and rejects
  patterns that escape it.
- **`joinwright.run(..., local=True)`**: `local=False` is the Python spelling of
  `--no-local`. `project` defaults to the current directory. An unexpected exception from
  the generator's code is raised as `GeneratorFailedError`, with the original as
  `__cause__`; joinwright's own errors pass through unchanged.
- `joinwright.runner.run_found()` runs an already discovered generator, for callers (the
  CLI) that print discovery warnings before running.
