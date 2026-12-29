<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/joinwright/joinwright/HEAD/docs/assets/logo-dark.png">
    <img alt="joinwright" width="420" src="https://raw.githubusercontent.com/joinwright/joinwright/HEAD/docs/assets/logo-light.png">
  </picture>
</h1>

[![CI](https://github.com/joinwright/joinwright/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/joinwright/joinwright/actions/workflows/ci.yml?query=branch%3Amain)
[![PyPI version](https://img.shields.io/pypi/v/joinwright)](https://pypi.org/project/joinwright/)
[![Python versions](https://img.shields.io/pypi/pyversions/joinwright)](https://pypi.org/project/joinwright/)
[![License: MIT](https://img.shields.io/pypi/l/joinwright)](https://github.com/joinwright/joinwright/blob/main/LICENSE)

A framework for writing code generators: declarative plans, safe syntax-aware edits, and
regeneration that protects hand edits.

joinwright is a Python library and command line tool. A generator is a small function that says
*what* should change in a project: create a file from a template, add an import, register a route,
set a key in `pyproject.toml`. joinwright handles *how*:

- **It edits by syntax, not with regular expressions**, and keeps your comments and formatting.
- **It shows a diff first.** `--dry-run` prints every change and writes nothing.
- **You can run it again.** What's already there isn't added twice.
- **It protects hand edits.** A manifest records what joinwright wrote, so a later run updates its own
  output, and stops before it overwrites yours.
- **It keeps up with your generators.** After you improve or upgrade one, `joinwright regenerate`
  updates everything it made, with the options you used.
- **It cleans up.** `joinwright prune` removes what your generators no longer make, but not what you changed
  or what was there first.

## Example

This generator adds a route to a FastAPI app. It creates a module from a template, then edits two
files that are already there:

<!-- file: examples/showcase/editing/.joinwright/generators/route.py -->
```python
"""The route generator. Run it with: joinwright run route"""

from dataclasses import dataclass, field

from joinwright import Context, Plan, generator, ops
from joinwright.anchors import Module, Variable


@dataclass
class Options:
    name: str = field(metadata={"help": "The route module, e.g. invoices."})


@generator("route", options=Options, identity=("name",))
def generate(opts: Options, ctx: Context) -> Plan:
    """Add a route module, register it in app/main.py and smoke-test it."""
    name = opts.name
    return Plan(
        [
            ops.Render("route.py.j2", f"app/routes/{name}.py", name=name),
            ops.AddImport("app/main.py", "app.routes", [name]),
            ops.InsertInto("app/main.py", Module(), f"app.include_router({name}.router)"),
            ops.AppendToList("tests/test_smoke.py", Variable("ROUTES"), f'"/{name}/"'),
        ]
    )
```

The fields of `Options` become command line flags:

<!-- session: editing -->
```console
$ joinwright run route --name invoices --dry-run
--- a/app/main.py
+++ b/app/main.py
@@ -4,7 +4,9 @@

 from app.routes import (
     health,  # always on, for the load balancer
+    invoices,
 )

 app = FastAPI(title="Acme")
 app.include_router(health.router)
+app.include_router(invoices.router)
--- /dev/null
+++ b/app/routes/invoices.py
@@ -0,0 +1,8 @@
+from fastapi import APIRouter
+
+router = APIRouter(prefix="/invoices")
+
+
+@router.get("/")
+def list_invoices() -> list[dict[str, str]]:
+    return []
--- a/tests/test_smoke.py
+++ b/tests/test_smoke.py
@@ -6,6 +6,7 @@
 ROUTES = [
     # every route the smoke test calls
     "/health",
+    "/invoices/",
 ]



Dry run: would create 1 file (app/routes/invoices.py) and modify 2 files (app/main.py, tests/test_smoke.py). Nothing was written.
```

Without `--dry-run`, it writes the files. The [showcase](https://github.com/joinwright/joinwright/blob/main/docs/showcase.md) has
many more examples, all with real output.

## Installation

joinwright needs Python 3.13 or newer.

```bash
uv add --dev joinwright   # in a project that uses uv
pip install joinwright
```

Editing YAML and TypeScript files needs an extra:

| To edit | Install |
|---|---|
| Python, TOML and JSON files, and [marked regions](https://github.com/joinwright/joinwright/blob/main/docs/decisions/0021-marked-regions.md) in any text file | `joinwright` |
| YAML files | `joinwright[yaml]` |
| TypeScript files | `joinwright[typescript]` |

Quote the name in a shell: `pip install 'joinwright[yaml,typescript]'`.

## Getting started

Create a generator in your project. It works right away, and comes with a template and tests:

<!-- session: starter -->
```console
$ joinwright new-generator hello
created  .joinwright/generators/hello.py
created  .joinwright/generators/templates/hello.txt.j2
created  .joinwright/tests/pytest.ini
created  .joinwright/tests/test_hello_generator.py

Created 4 files.
Try it with 'joinwright run hello --help', and test it with 'pytest .joinwright/tests'.
$ joinwright run hello --name Ada
created  Ada.txt

Created 1 file. Updated .joinwright/manifest.toml.
$ joinwright status
PATH      GENERATOR   WHAT   STATE
Ada.txt   hello       file   ok

The one recorded file or edit is as joinwright left it.
```

Then change it into what you need. [Writing a generator](https://github.com/joinwright/joinwright/blob/main/docs/authoring.md)
is the guide: which operation to use for what, a tutorial, testing with `joinwright.testing`, and
publishing generators as a package.

| Command | What it does |
|---|---|
| `joinwright list` | Lists the generators: built-in, from installed packages, and the project's own |
| `joinwright show NAME` | Shows a generator's options |
| `joinwright run NAME` | Runs a generator; `--dry-run` only shows the diff |
| `joinwright regenerate` | Repeats the recorded runs, e.g. after upgrading a generator; `joinwright regenerate NAME --option value` changes one option, and `--check` fails if something is out of date |
| `joinwright status` | Shows what was generated, and what was changed by hand since; `--check` fails if anything was |
| `joinwright prune` | Removes what's no longer generated, if nobody changed it and nothing else needs it; `--dry-run` only shows the diff |
| `joinwright forget NAME …` | Drops a recorded run, without changing its files; `--prune` removes what it made too |
| `joinwright new-generator NAME` | Creates a generator in `.joinwright/generators/` |

The same from Python:

```python
import joinwright

result = joinwright.run("hello", options={"name": "Grace"}, dry_run=True)
print(result.diff)
```

Generators are Python code and run with your permissions, including those in a project's
`.joinwright/` directory. `joinwright run NAME --no-local` runs none of the project's own code.

## Status

joinwright is young, and its API can still change in a 0.x release.
[What stays stable](https://github.com/joinwright/joinwright/blob/main/docs/decisions/0029-the-public-api-and-what-stays-stable-in-0-x.md)
says what you can count on, and the [changelog](https://github.com/joinwright/joinwright/blob/main/CHANGELOG.md) what changed. The
[roadmap](https://github.com/joinwright/joinwright/blob/main/docs/roadmap.md) has what may come next, and the
[design](https://github.com/joinwright/joinwright/blob/main/docs/design.md) how it works.

## Development

```bash
uv sync
uv run pytest                     # tests, with a 95% line + branch coverage gate
uv run pytest .joinwright/tests   # tests of this repository's own generators
uv run ruff check . && uv run ruff format --check . && uv run mypy
uv run python scripts/update_showcase.py   # regenerate the output shown in the docs
```

[RELEASING.md](https://github.com/joinwright/joinwright/blob/main/RELEASING.md) describes how releases are made.
