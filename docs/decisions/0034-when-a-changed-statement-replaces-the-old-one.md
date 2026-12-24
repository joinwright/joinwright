# 0034: When a changed statement replaces the old one

- **Status:** Accepted (maintainer decisions in PR #35)
- **Date:** 2026-12-24
- **Phase:** 11

## Context

If a generator changes `app.include_router(x)` to `app.include_router(x, prefix="/v1")`, the new line is
added next to the old one, and the router is registered twice. A record has the old code, but nothing says
that the new line is a new version of it, and not one more line. Replacing the wrong one is a removal nobody
asked for, which a run must never do ([ADR-0032](0032-removing-whats-no-longer-generated.md)).

## Decision

### Both have to be about the same thing

| Op | About the same thing if |
|---|---|
| `InsertInto` of an assignment | Both assign the same name |
| `InsertInto` of a call | Both call the same function, and either both have positional arguments and all those they share are the same, or one of the two has no arguments at all |
| `AddImport` | Name by name: both bind the name, to different things |
| `AppendToArray` of a requirement, in `project.dependencies`, `project.optional-dependencies`, `dependency-groups` or `build-system.requires` | Both are for the same package |

**Nothing else is replaced.** The new one is added, with a warning about the old one, and `prune` removes the
old one. That includes other arrays, every list, other statements such as an `if`, and an `InsertInto` with
several statements. These don't replace:

| Old | New | Why |
|---|---|---|
| `app.add_middleware(Cors)` | `app.add_middleware(Metrics)` | The first argument differs |
| `register(app, users)` | `register(app, billing)` | The second argument differs |
| `app.add_middleware(cls=Cors)` | `app.add_middleware(cls=Metrics)` | They share no positional argument |
| `setup(debug=False)` | `setup(debug=True)` | The same |
| `if settings.debug:` with `app.add_middleware(Cors)` in it | The same `if`, with `app.add_middleware(Metrics)` | It's a block |
| `"E"` in `tool.ruff.lint.select` | `"B"` | It isn't a requirement |

`setup()` does become `setup(debug=True)`, since the first has no arguments.

### When it's replaced

- The old one is exactly as recorded, in the same place (file, op, anchor and position), and the run no longer
  makes it. It may have been marked as no longer generated before, as when a feature is turned off and
  on again.
- The new one isn't in the file yet. So a project that already has both versions, from 0.2.0 or before, isn't
  repaired by a run. `prune` removes the old one.
- Only one old and one new statement match. If more could, nothing is replaced.
- It's written where the old one was, and a comment at the end of the line stays.
- It uses no name that the same body defines below the old one, such as a function that the run has just
  added there. If it does, it's added as before, with the warning about the old one, so nothing is used above
  the place that defines it. That holds if the name is defined above as well, since that may be an old
  version of it, and if it's only used in a `lambda`. In TypeScript, a function or a type below is fine, since
  those are there from the start. `prune` then removes the old one, unless something above the new one
  uses it. *(Added in the review of PR #38.)*
- A statement that was there before joinwright is replaced too, as `SetKey` does with a value, and keeps its
  mark ([ADR-0033](0033-recording-what-was-there-before-joinwright.md)). An import that was there
  before isn't: that's a conflict, as below.
- If another setup of the generator has the old statement too, it's replaced with a warning, as for a shared
  value ([ADR-0030](0030-changing-the-options-of-an-earlier-run.md)). If another generator has it, the
  new one is added next to it, except for an import, which is then a conflict.
- In `regenerate`, a run whose turn is still to come doesn't stand in the way: another setup's statement or
  import, or another generator's import. It has its say then. If two generators both import a name
  from elsewhere now, neither could go first otherwise. If the second one still wants the old import, that's a
  conflict, and nothing is written. *(Added in the review of PR #38.)*
- **Imports go name by name**, so `from a import x, y` can become `from a import x` and `from b import y`. `y`
  is taken out of the old import. Compared as whole statements, these wouldn't match, and the new `y` would
  be a conflict with joinwright's own import.

### An import that changes what a name means is a conflict

If the file already imports the name from somewhere else, or defines it at its top level, `AddImport` is a
`ConflictError`, exit `3`, in Python as it is in TypeScript. `--overwrite` can't fix it, and the message says
so. An import that the run itself made, and no longer makes, is replaced as above.

If someone changed an import of the run by hand, so that the name now comes from elsewhere, that's a hand edit,
and stops the run in both languages. `--keep` leaves it. *(Added in the review of PR #38.)*

If another generator made the import that's there, the message names that generator. Its code uses the name as
it is, so adding the new import next to it would break that code.

These aren't conflicts:

- `import xml.dom` and `import xml.sax`: both bind `xml`, to the same package;
- a name that the file imports in `try` and again in `except ImportError`, such as `import tomllib` and
  `import tomli as tomllib`, when the generator wants one of the two. It counts as there, and nothing is
  added, since an import at the top would fail where the other one is needed. The same goes for the
  branches of an `if`, other than `if TYPE_CHECKING:` *(added in the review of PR #38)*;
- the same import under `if TYPE_CHECKING:`.

## Alternatives considered

- **Replace if they're the only old and the only new one**, as the roadmap had it, for every statement or for
  those the table doesn't name. It would replace `Cors` with `Metrics` and `E` with `B`, and does nothing
  for a generator that adds three routers.
- **Replace a block, such as an `if`, that has the same first line.** What's in it may be about something else,
  as with `Cors` and `Metrics`. It can be added once a real generator needs it.
- **The same function and first argument.** Too loose when the first argument is the app.
- **The generator names its statements**: `InsertInto(..., id="router")`. Exact, but every author has to do it
  before the first release that needs it, and the manifest needs a field. It can still be added.
- **Only warn about an import that changes a name.** The file is then already wrong.

## Consequences

- It's a rule that authors have to know, so the authoring guide gets the table.
- A generator that changes a keyword of a call without positional arguments leaves two calls, with a warning,
  until someone runs `prune`.
- Runs that pass today can stop at an import, so it goes under **Breaking** in the changelog, in a minor
  release.
