# joinwright

A framework for writing code generators: declarative plans, safe syntax-aware edits, and
regeneration that protects hand edits.

joinwright is a Python library and CLI. A generator is a small function that says *what*
should change in a project: render a new file from a template, add an import, register a
route, set a key in `pyproject.toml`. joinwright handles *how*: it edits existing files by
syntax rather than by regex, shows every change as a diff before writing, can be re-run
without duplicating code, and keeps a manifest so it won't overwrite generated code you
have edited by hand.

## Status

**Early development, not usable yet.** The core library can already apply a plan from
Python and show the diff, but there are no generators, edits to existing files or CLI
commands yet:

```python
from joinwright import Plan, execute, ops

plan = Plan([ops.CreateFile("hello.txt", "Hello!\n")])
print(execute(plan, ".", dry_run=True).diff)
```
 See the [design](docs/design.md) for what is being built, the
[implementation plan](docs/plan.md) for progress, and the [roadmap](docs/roadmap.md) for
what comes after.

## Development

```bash
uv sync
uv run pytest   # tests, with a 95% line + branch coverage gate
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

Releases are described in [RELEASING.md](RELEASING.md).
