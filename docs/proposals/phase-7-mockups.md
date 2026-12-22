# Phase 7 mockups

What the recommendations in [`phase-7-decisions.md`](phase-7-decisions.md) look like to a
generator author. Once decided, they're the spec for the tests, and the showcase and
`docs/authoring.md` replace this file in `Phase 7 (4/4)`.

Output marked **real** comes from a throwaway version run on the showcase's `starter` project;
the rest is written by hand. `(D…)` refers to the brief. Questions for you are marked **Q1**,
**Q2**, …

## 1. Scaffolding a generator

**Real**, except the last line, which is new:

```console
$ joinwright new-generator service
created  .joinwright/generators/service.py
created  .joinwright/generators/templates/service.txt.j2
created  .joinwright/tests/test_service_generator.py

Created 3 files.
Try it with 'joinwright run service --help', and test it with 'pytest .joinwright/tests'.
```

**Q1.** Is the last line useful, or noise? No other command suggests a next step after it
succeeds.

`.joinwright/generators/service.py` (D5):

```python
"""The service generator. Run it with: joinwright run service"""

from dataclasses import dataclass, field

from joinwright import Context, Plan, generator, ops


@dataclass
class Options:
    name: str = field(metadata={"help": "What to generate, e.g. invoices."})


@generator("service", options=Options)
def generate(opts: Options, ctx: Context) -> Plan:
    """Say what this generates."""
    return Plan(
        [
            ops.Render("service.txt.j2", f"{opts.name}.txt", name=opts.name),
            # What else a plan can do:
            # https://github.com/joinwright/joinwright/blob/main/docs/authoring.md
        ]
    )
```

`.joinwright/generators/templates/service.txt.j2`. All of a project's local generators share this
directory, so the file has the generator's name:

```
Hello from {{ name }}!
```

`.joinwright/tests/test_service_generator.py` (D4):

```python
"""Tests for the service generator. Run them with: pytest .joinwright/tests"""

from pathlib import Path

from joinwright.testing import Project

ROOT = Path(__file__).parents[2]  # the project whose generators to test
OPTIONS = {"name": "example"}


def test_creates_the_file(tmp_path: Path) -> None:
    project = Project(tmp_path, generators_from=ROOT)
    result = project.run("service", options=OPTIONS)
    assert result.changed_paths == ("example.txt",)
    assert project.read("example.txt") == "Hello from example!\n"


def test_a_second_run_changes_nothing(tmp_path: Path) -> None:
    project = Project(tmp_path, generators_from=ROOT)
    project.assert_idempotent("service", options=OPTIONS)
```

It works before you change anything (**real**):

```console
$ joinwright list
NAME             DESCRIPTION                  SOURCE
fastapi-router   Add a FastAPI router and…    joinwright-fastapi 0.1.0
license          Add a LICENSE file.          built-in
service          Say what this generates.     project: .joinwright/generators/service.py
$ joinwright run service --name invoices --dry-run
--- /dev/null
+++ b/invoices.txt
@@ -0,0 +1 @@
+Hello from invoices!

Dry run: would create 1 file (invoices.txt). Nothing was written.
$ pytest -q .joinwright/tests
..                                                                               [100%]
2 passed in 0.06s
```

The tests need pytest and joinwright, but the project doesn't have to depend on either:
`uvx --with joinwright pytest .joinwright/tests` works in a project that isn't Python at all (once
0.1.0 is on PyPI).

**Q2.** Is `name` a good first option? Most generators have one, but `joinwright new-generator
service` followed by `joinwright run service --name …` has two different names in it.

## 2. When it can't scaffold

The project already has a generator with that name, in any file (D6c):

```console
$ joinwright new-generator changelog
Error: This project already has a generator named 'changelog', in .joinwright/generators/docs.py.
Choose another name, or edit that one.
[exit 3]
```

A file is in the way (`service.py` exists, but defines no `service` generator):

```console
$ joinwright new-generator service
Error: Render '.joinwright/generators/service.py': the file already exists with different content, and joinwright won't overwrite it.
Move or delete .joinwright/generators/service.py and run again.
[exit 3]
```

A name that isn't valid:

```console
$ joinwright new-generator MyService
Usage: joinwright new-generator [OPTIONS] NAME
Try 'joinwright new-generator --help' for help.

Error: Generator name 'MyService' is not valid: use lowercase letters and digits, separated by single hyphens, starting with a letter (e.g. 'fastapi-router')
[exit 2]
```

The name of a built-in is allowed, with a warning:

```console
$ joinwright new-generator license
Warning: generator 'license' from .joinwright/generators/license.py replaces the built-in one.
created  .joinwright/generators/license.py
created  .joinwright/generators/templates/license.txt.j2
created  .joinwright/tests/test_license_generator.py

Created 3 files.
Try it with 'joinwright run license --help', and test it with 'pytest .joinwright/tests'.
```

## 3. Testing a generator that edits files

The showcase's `route` generator renders a module and edits `app/main.py` and
`tests/test_smoke.py`. Its test gives the project the files it edits:

```python
from pathlib import Path

from joinwright.testing import Project, assert_snapshot

HERE = Path(__file__).parent
ROOT = HERE.parents[1]

MAIN = """\
from fastapi import FastAPI

app = FastAPI()
"""


def test_adds_and_registers_a_route(tmp_path: Path) -> None:
    files = {"app/main.py": MAIN, "tests/test_smoke.py": "ROUTES = []\n"}
    project = Project(tmp_path, files, generators_from=ROOT)
    result = project.run("route", options={"name": "invoices"})
    assert "app.include_router(invoices.router)" in project.read("app/main.py")
    assert_snapshot(result.diff, HERE / "snapshots" / "route.diff")
```

When the output changes, the snapshot fails and says how to accept it:

```
AssertionError: the text doesn't match .joinwright/tests/snapshots/route.diff:

--- snapshot
+++ actual
@@ -8 +8 @@
-+app.include_router(invoices.router)
++app.include_router(invoices.router, prefix="/v1")

If the new text is right, run the tests again with JOINWRIGHT_UPDATE_SNAPSHOTS=1 and review the change.
```

`assert_idempotent` fails with what the second run would do. **Real**, for a generator that
numbers its file by counting the ones already there:

```
AssertionError: running 'adr' a second time changes the project again:

--- /dev/null
+++ b/docs/decisions/0003-caching.md
@@ -0,0 +1 @@
+# 3. caching
```

**Q3.** Should that message also name the likely cause ("does it read files it creates?")? It
would help with this mistake, but mislead with others.

## 4. Testing a generator in a package

Part of `fastapi-router`'s tests, rewritten. The versions of these tests I tried passed on the
throwaway helpers, against the real sample app:

```python
import shutil
from pathlib import Path

import pytest

from joinwright.testing import Project
from joinwright_fastapi.router import router

SAMPLE_APP = Path(__file__).parent.parent / "sample-app"


@pytest.fixture
def app(tmp_path: Path) -> Project:
    """A fresh copy of the sample app."""
    ignore = shutil.ignore_patterns("__pycache__", ".*_cache", ".joinwright")
    return Project(shutil.copytree(SAMPLE_APP, tmp_path / "app", ignore=ignore))


def test_the_generated_code_works(app: Project) -> None:
    app.run(router, options={"name": "invoices"})
    app.python("-m", "pytest")
    app.python("-m", "ruff", "check", ".")


def test_a_second_run_changes_nothing(app: Project) -> None:
    app.assert_idempotent(router, options={"name": "invoices"})
```

One test keeps using the name, `app.run("fastapi-router", ...)`, to check the entry point.

## 5. The authoring guide

The outline of `docs/authoring.md` (D8):

1. **What do I use?** The table below, first, since it's what people come back for.
2. **Your first generator.** Scaffold it, then turn it into a small `route` generator: change the
   template, edit an existing file, dry run, run, run again.
3. **Options.** Field types and the flags they become, help text, checks in `__post_init__`.
4. **Templates.** Where they go, undefined variables, whitespace, writing a literal `{{`.
5. **Editing files.** Anchors, what "already there" means for each op, what happens when an anchor
   is missing, and when op order matters.
6. **Reading the project.** `ctx.read`, `ctx.exists`, `ctx.glob`, and staying idempotent when a
   generator reads files it also writes.
7. **Running again.** What happens to hand edits and deleted files, from the author's side.
8. **Testing.** `Project`, the assertions, and running the tests in CI.
9. **Publishing.** Moving a generator into a package: `pyproject.toml`, the entry point, naming,
   and what changes in the tests. `fastapi-router` is the complete example.

The table:

| I want to… | Use |
|---|---|
| Create a file from a template | `ops.Render` |
| Create a file from text I already have | `ops.CreateFile` |
| Import something in a Python file | `ops.AddImport` |
| Add a statement, function or class to a Python file, e.g. register a router | `ops.InsertInto`, with an anchor for where |
| Add a value to a list in a Python file, e.g. `INSTALLED_APPS` | `ops.AppendToList` |
| Add a Python dependency | `ops.AddDependency` |
| Set a value in a TOML, JSON or YAML file | `ops.SetKey` |
| Add to an array in a TOML, JSON or YAML file, e.g. a CI step | `ops.AppendToArray` |
| Own a block of any text file, e.g. a README section | `ops.ReplaceRegion` |
| Do something no op does | Write it into a file you create, or [say what's missing](https://github.com/joinwright/joinwright/issues) |

**Q4.** Is the last row right? A package can add its own ops with an edit backend (ADR-0014), but
I'd leave that out of a first guide and only link the ADR.
