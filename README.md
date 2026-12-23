<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/joinwright/joinwright/HEAD/docs/assets/logo-dark.png">
    <img alt="joinwright" width="420" src="https://raw.githubusercontent.com/joinwright/joinwright/HEAD/docs/assets/logo-light.png">
  </picture>
</h1>

A framework for writing code generators: declarative plans, safe syntax-aware edits, and
regeneration that protects hand edits.

joinwright is a Python library and CLI. A generator is a small function that says *what*
should change in a project: render a new file from a template, add an import, register a
route, set a key in `pyproject.toml`. joinwright handles *how*: it edits existing files by
syntax rather than by regex, shows every change as a diff before writing, can be re-run
without duplicating code, and keeps a manifest so it won't overwrite generated code you
have edited by hand.

## Status

**Early development.** joinwright can run generators that create files, edit existing
Python files (add imports, insert code into modules, classes and functions, append to
lists), add imports to TypeScript files, and edit TOML, JSON and YAML files as data (set a key, append to an array, add a
Python dependency, changing only those lines), from the command line or from Python. Generated files are recorded in
`.joinwright/manifest.toml`, so a re-run updates them and stops before overwriting a hand
edit. Edits to existing files are recorded too, so a generator can update a function it
inserted, and a line you removed isn't put back; `joinwright status` shows what was
generated and what changed by hand since. Marked regions edit any text file between
`BEGIN joinwright:<id>` and `END joinwright:<id>` comments. See the [design](docs/design.md) for what is being built, the
[implementation plan](docs/plan.md) for progress, and the [roadmap](docs/roadmap.md) for
what comes after. The [showcase](docs/showcase.md) shows everything that works today,
with real output.

## Quickstart

```console
$ joinwright list
NAME      DESCRIPTION           SOURCE
license   Add a LICENSE file.   built-in

$ joinwright show license        # its options
$ joinwright run license --holder "Ada Lovelace" --year 2026 --dry-run   # show the diff
$ joinwright run license --holder "Ada Lovelace" --year 2026
created  LICENSE

Created 1 file.
```

A generator is a function that returns a plan. Put one in
`.joinwright/generators/hello.py` in your project, and `joinwright run hello --name Ada`
runs it:

```python
from dataclasses import dataclass

from joinwright import Context, generator, ops


@dataclass
class Options:
    name: str


@generator("hello", options=Options)
def hello(opts: Options, ctx: Context) -> list[ops.CreateFile]:
    """Write a greeting."""
    return [ops.CreateFile("hello.txt", f"Hello {opts.name}!\n")]
```

`joinwright new-generator hello` creates a file like this one, with a template and tests to
start from, and [Writing a generator](docs/authoring.md) is the guide. The same runs from Python: `joinwright.run("hello", options={"name": "Ada"}, dry_run=True)`.

## Development

```bash
uv sync
uv run pytest   # tests, with a 95% line + branch coverage gate
uv run pytest .joinwright/tests   # tests of this repository's own generators
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

Releases are described in [RELEASING.md](RELEASING.md).
