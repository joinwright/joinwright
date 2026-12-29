# Writing a generator

A generator is a Python function that returns a **plan**: a list of operations ("ops") such as
"create this file" or "add this import". joinwright applies them, shows the diff, and makes sure
a second run doesn't do them twice.

The command output and the longer code blocks on this page are generated from real runs and
files by [`scripts/update_showcase.py`](../scripts/update_showcase.py); CI checks that they're
current.

- [What do I use?](#what-do-i-use)
- [Your first generator](#your-first-generator)
- [Options](#options)
- [Templates](#templates)
- [Editing files](#editing-files)
- [Reading the project](#reading-the-project)
- [Running again](#running-again)
- [Changing your generator](#changing-your-generator)
- [Testing](#testing)
- [Publishing](#publishing)

## What do I use?

| I want to… | Use |
|---|---|
| Create a file from a template | `ops.Render` |
| Create a file from text I already have | `ops.CreateFile` |
| Create a file that people will then edit, e.g. a decision record | `ops.CreateOnce`, around either of those |
| Create the next numbered file, e.g. a migration | `ops.CreateOnce`, and [look up the number](#numbered-files) |
| Import something in a Python or TypeScript file | `ops.AddImport` |
| Add a statement, function or class to a Python or TypeScript file, e.g. register a router | `ops.InsertInto`, with an [anchor](#anchors) for where |
| Add a value to a list in a Python or TypeScript file, e.g. `INSTALLED_APPS` | `ops.AppendToList` |
| Add a Python dependency | `ops.AddDependency` |
| Set a value in a TOML, JSON or YAML file | `ops.SetKey` |
| Add to an array in a TOML, JSON or YAML file, e.g. a CI step | `ops.AppendToArray` |
| Own a block of any text file, e.g. a README section | `ops.ReplaceRegion` |
| Do something no op does | Write it into a file you create, or [say what's missing](https://github.com/joinwright/joinwright/issues) |

Editing YAML needs the `yaml` extra, `joinwright[yaml]`, and TypeScript the `typescript` extra. A
package can also bring [ops of its own](#operations-of-your-own).

## Your first generator

We'll build `route`, which adds a route to a small FastAPI app: it creates the module, registers
it in `app/main.py`, and adds it to a smoke test.

### Set up

You need [uv](https://docs.astral.sh/uv/) and git. The app is in joinwright's repository, whose
environment has everything this tutorial uses:

```bash
git clone https://github.com/joinwright/joinwright
cd joinwright
uv sync
source .venv/bin/activate
cp -R examples/showcase/editing ../acme   # the app, with the finished generator
cd ../acme
rm -r .joinwright                         # the finished generator
```

This is the file the generator has to edit, `app/main.py`:

<!-- file: examples/showcase/editing/app/main.py -->
```python
"""The Acme API."""

from fastapi import FastAPI

from app.routes import (
    health,  # always on, for the load balancer
)

app = FastAPI(title="Acme")
app.include_router(health.router)
```

And `tests/test_smoke.py` requests every route in a list:

<!-- file: examples/showcase/editing/tests/test_smoke.py -->
```python
"""Every route answers."""

from app.main import app
from fastapi.testclient import TestClient

ROUTES = [
    # every route the smoke test calls
    "/health",
]


def test_routes_answer() -> None:
    client = TestClient(app)
    for route in ROUTES:
        assert client.get(route).status_code == 200
```

### Start from a scaffold

`new-generator` creates a generator that already runs:

<!-- session: starter -->
```console
$ joinwright new-generator route
created  .joinwright/generators/route.py
created  .joinwright/generators/templates/route.txt.j2
created  .joinwright/tests/pytest.ini
created  .joinwright/tests/test_route_generator.py

Created 4 files.
Try it with 'joinwright run route --help', and test it with 'pytest .joinwright/tests'.
$ joinwright run route --name invoices --dry-run
--- /dev/null
+++ b/invoices.txt
@@ -0,0 +1 @@
+Hello from invoices!

Dry run: would create 1 file (invoices.txt). Nothing was written.
```

In a project of your own, commit these files: everyone who has the project then has the generator.

### Change the template

The new file will be Python, so rename the template:

```bash
mv .joinwright/generators/templates/route.txt.j2 .joinwright/generators/templates/route.py.j2
```

Then make it a route module. Templates are [Jinja](https://jinja.palletsprojects.com/):
`{{ name }}` is replaced by the variable `name`.

<!-- file: examples/showcase/editing/.joinwright/generators/templates/route.py.j2 -->
```jinja
from fastapi import APIRouter

router = APIRouter(prefix="/{{ name }}")


@router.get("/")
def list_{{ name }}() -> list[dict[str, str]]:
    return []
```

### Plan the changes

Now `.joinwright/generators/route.py`. Replace what the scaffold put there with:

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

- `Options` declares the command line: `name` becomes `--name`, required because it has no
  default.
- `identity` names the options that make a [separate setup](#choosing-the-identity): here, one per
  route.
- `Render` creates the module. The template's variables are passed by name.
- `AddImport` adds `from app.routes import invoices`, or adds `invoices` to that import if there
  is one.
- `InsertInto` adds a statement. `Module()` is an anchor, the whole file, and code goes at its end
  unless you say otherwise.
- `AppendToList` adds a value to the list assigned to `ROUTES`. The value is *code*, which is why
  the string has quotes inside its quotes.

The function only describes the changes. It never writes a file itself, so a dry run is always
safe.

### Run it, twice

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
$ joinwright run route --name invoices
modified app/main.py
created  app/routes/invoices.py
modified tests/test_smoke.py

Created 1 file and modified 2 files. Updated .joinwright/manifest.toml.
$ joinwright run route --name invoices
Nothing to change; the project is already up to date.
```

The second run found all four changes already made. joinwright also recorded them in
`.joinwright/manifest.toml`, which it uses to [protect hand edits](#running-again). Commit that
file too.

### Test it

The scaffold's tests now fail, with "the file doesn't exist, so it can't be edited". They run the
generator in an empty project, and `route` edits `app/main.py`, which isn't there. A generator that
edits files needs tests that start from a project with those files.

Replace everything in `.joinwright/tests/test_route_generator.py` with this. The `project` fixture
copies the app, and the first test also runs the app's own tests after generating:

<!-- file: examples/showcase/editing/.joinwright/tests/test_route_generator.py -->
```python
"""Tests for the route generator.

Run them with: pytest .joinwright/tests
"""

import shutil
from pathlib import Path

import pytest

from joinwright.testing import Project

ROOT = Path(__file__).parents[2]  # the project whose generators to test
OPTIONS = {"name": "example"}


@pytest.fixture
def project(tmp_path: Path) -> Project:
    """A copy of the app, to run the generator in."""
    for directory in ("app", "tests"):
        shutil.copytree(ROOT / directory, tmp_path / directory)
    return Project(tmp_path, generators_from=ROOT)


def test_adds_a_route_that_answers(project: Project) -> None:
    result = project.run("route", options=OPTIONS)
    assert set(result.changed_paths) == {
        "app/routes/example.py",
        "app/main.py",
        "tests/test_smoke.py",
    }
    project.python("-m", "pytest")  # the app's own tests, which now call /example/ too


def test_a_second_run_changes_nothing(project: Project) -> None:
    project.assert_idempotent("route", options=OPTIONS)
```

<!-- session: editing -->
```console
$ pytest -q .joinwright/tests | sed 's/ in .*//'
..                                                                               [100%]
2 passed
```

(`sed` only removes the time from pytest's summary.) That's a complete generator. The rest of this
page is for looking things up.

## Options

Options are the fields of a dataclass. Each becomes a flag, with `_` turned into `-`:

| Field | Flag |
|---|---|
| `name: str`, without a default | `--name TEXT`, required |
| `str`, `int`, `float` or `Path`, with a default | `--name VALUE` |
| `notify: bool = True` | `--notify` and `--no-notify` |
| an `Enum` | one of the enum's **values** |
| `region: list[str]` | `--region eu --region us` |
| `environment: str \| None = None` | `--environment TEXT`; `None` if it isn't given |

Any other type is an error as soon as the generator loads, and so is a name `joinwright run` uses
itself, such as `project` or `dry_run`.

<!-- file: examples/showcase/authoring/.joinwright/generators/deploy.py -->
```python
"""The deploy generator. Run it with: joinwright run deploy"""

from dataclasses import dataclass, field
from enum import Enum

from joinwright import Context, Plan, generator, ops


class Runner(Enum):
    LINUX = "ubuntu-latest"
    MAC = "macos-latest"


@dataclass
class Options:
    service: str = field(metadata={"help": "The service to deploy, e.g. billing."})
    runner: Runner = field(default=Runner.LINUX, metadata={"help": "Where the job runs."})
    timeout_minutes: int = field(default=10, metadata={"help": "When to give up."})
    notify: bool = field(default=True, metadata={"help": "Post the result to the team's chat."})
    region: list[str] = field(default_factory=list, metadata={"help": "Repeat for each region."})
    environment: str | None = field(default=None, metadata={"help": "A GitHub environment."})

    def __post_init__(self) -> None:
        if not 1 <= self.timeout_minutes <= 60:
            raise ValueError("--timeout-minutes must be from 1 to 60")


@generator("deploy", options=Options)
def generate(opts: Options, ctx: Context) -> Plan:
    """Add a workflow that deploys a service."""
    path = f".github/workflows/deploy-{opts.service}.yml"
    return Plan([ops.Render("deploy.yml.j2", path, opts=opts)])
```

Help text goes in `metadata`. Check values in `__post_init__`: a `ValueError` there becomes a
usage error.

<!-- session: authoring -->
```console
$ joinwright show deploy
deploy: Add a workflow that deploys a service.
Source: project (.joinwright/generators/deploy.py)

Usage: joinwright run deploy [OPTIONS]

Options:
  --service TEXT                  The service to deploy, e.g. billing.
                                  [required]
  --runner [ubuntu-latest|macos-latest]
                                  Where the job runs.  [default: ubuntu-
                                  latest]
  --timeout-minutes INTEGER       When to give up.  [default: 10]
  --notify / --no-notify          Post the result to the team's chat.
                                  [default: notify]
  --region TEXT                   Repeat for each region.
  --environment TEXT              A GitHub environment.
$ joinwright run deploy --service billing --timeout-minutes 90
Usage: joinwright run deploy [OPTIONS]
Try 'joinwright run deploy --help' for help.

Error: Invalid options for generator 'deploy': --timeout-minutes must be from 1 to 60.
[exit 2]
```

**Check names that end up in code.** A name such as `line items` isn't valid in Python. An op may
reject it, with an error about the op rather than the option, but `Render` writes whatever it's
given. [`fastapi-router`](../examples/joinwright-fastapi/src/joinwright_fastapi/router.py) shows a
check that tells the user what to type instead.

**Work out other values in a property**, such as a file name made from a title. `__post_init__` and
the generator can both use it, and it doesn't become a flag, since it isn't a field:

```python
@property
def file_name(self) -> str:
    return re.sub(r"[^a-z0-9]+", "-", self.title.lower()).strip("-")
```

**Options mustn't be secrets.** The options of each run are recorded in the manifest, which you
commit.

## Templates

`Render` looks for templates in the `templates/` directory next to the generator's file. The
`.j2` ending is a convention. Use one ending that says what the file becomes, as in
`deploy.yml.j2`.

This is the template of the `deploy` generator above:

<!-- file: examples/showcase/authoring/.joinwright/generators/templates/deploy.yml.j2 -->
```jinja
name: Deploy {{ opts.service }}
on:
  push:
    branches: [main]
jobs:
  deploy:
    runs-on: {{ opts.runner.value }}
    timeout-minutes: {{ opts.timeout_minutes }}
    {% if opts.environment is not none %}
    environment: {{ opts.environment }}
    {% endif %}
    steps:
      - uses: actions/checkout@v7
      {% for region in opts.region %}
      - run: ./deploy.sh {{ opts.service }} {{ region }} {% raw %}${{ github.sha }}{% endraw +%}
      {% endfor %}
      {% if opts.notify %}
      - run: ./notify.sh {{ opts.service }}
      {% endif %}
```

<!-- session: authoring -->
```console
$ joinwright run deploy --service billing --region eu --region us --dry-run
--- /dev/null
+++ b/.github/workflows/deploy-billing.yml
@@ -0,0 +1,13 @@
+name: Deploy billing
+on:
+  push:
+    branches: [main]
+jobs:
+  deploy:
+    runs-on: ubuntu-latest
+    timeout-minutes: 10
+    steps:
+      - uses: actions/checkout@v7
+      - run: ./deploy.sh billing eu ${{ github.sha }}
+      - run: ./deploy.sh billing us ${{ github.sha }}
+      - run: ./notify.sh billing

Dry run: would create 1 file (.github/workflows/deploy-billing.yml). Nothing was written.
```

- **An undefined variable is an error**, not an empty string. Pass everything the template uses to
  `Render`, and test optional values with `{% if x is not none %}`.
- **A line with only a `{% … %}` tag disappears**, unlike in Cookiecutter and Copier, so you can
  indent tags to match the output.
- **A `{% … %}` tag at the end of a line takes the line break with it.** `+%}` keeps it, as in the
  `deploy.sh` line. `{{ … }}` doesn't have this problem.
- **For a literal `{{`**, as in GitHub Actions, put the text between `{% raw %}` and
  `{% endraw %}`.
- **Nothing is escaped.** A value goes into the file as it is, so quotes in it can break the code
  around it. The `tojson` filter writes a value as a quoted string that JSON and YAML can read.

## Editing files

Every edit does nothing if the change is already there. What counts as "there" depends on the op:

| Op | Already there if | In the way |
|---|---|---|
| `Render`, `CreateFile` | the file has the same text | a file with other text is a conflict |
| `CreateOnce` | the file exists, whatever is in it | nothing |
| `AddImport` | an import at the top level gives the same name to the same thing | another import or definition of the name is a conflict, unless an earlier run made that import and this one no longer does |
| `InsertInto` | the same statements are anywhere in the body it goes into | a function or class with the same name but other code is a conflict; in TypeScript, so is any other declaration or import of the name |
| `AppendToList` | an element means the same: `'a'` is `"a"` | |
| `AddDependency` | the list has the package, in any version | |
| `SetKey` | the key has that value | another value is a conflict |
| `AppendToArray` | an element is equal | |
| `ReplaceRegion` | the region has that content | other content is a conflict; an empty region is filled |

Code is compared by meaning, so formatting doesn't matter. A conflict stops the run before anything
is written. `CreateOnce` never conflicts, and isn't recorded in the manifest, so a generator that
uses only `CreateOnce` doesn't create one. If the file, definition, value or region is one
joinwright wrote and nobody changed since, it's updated instead; see [Running
again](#running-again).

`InsertInto`, `SetKey` and `ReplaceRegion` accept `replace=True`, to replace what's in the way.
That includes code people wrote, so the user should expect it.

### Anchors

An anchor says where in a file an edit goes. They're in `joinwright.anchors`:

```python
[
    # At the end of the file, or at the start, after its docstring and imports.
    ops.InsertInto("app/main.py", Module(), "app.include_router(users.router)"),
    ops.InsertInto("app/main.py", Module(), "configure_logging()", position="start"),
    # In a class.
    ops.InsertInto("app/models.py", Class("User"), "def name(self) -> str: ..."),
    # Next to a statement, here one in a function.
    ops.InsertInto(
        "app/factory.py",
        Statement("return app", within=Function("create_app")),
        "app.include_router(users.router)",
        position="before",
    ),
    # A list in a class.
    ops.AppendToList("app/settings.py", Class("Settings").variable("plugins"), '"users"'),
]
```

- **An anchor that isn't found is an error**, with a suggestion if there's a similar name, and
  nothing is written. Say in the generator's description what it expects of the project.
- **Definitions inside `if` or `try` blocks aren't found**, only those directly in the module,
  class or function.
- **In TypeScript, the same anchors work.** `Function("load")` also finds `const load = () => { … }`,
  `Class("Api").function("get")` a method, and `Statement` a class member if it's `within` a class.
  Interfaces, enums, types and object literals have no anchor yet. The details are in
  [ADR-0027](decisions/0027-what-the-shared-ops-and-anchors-mean-in-typescript.md), and there's an
  example in the [showcase](showcase.md#14-editing-typescript-files).
- **The end of a function is after its `return`**, where code never runs. Insert before the
  `return` statement instead, as above.

### Order

Ops run in the order you list them, and each sees what the ones before it did. So an op that
creates a file comes before the ops that edit it.

**Don't edit what an earlier op in the same plan inserted or set.** That's an error, "the plan
changes its own edit", because the next run would take the later edit for one made by hand
([ADR-0028](decisions/0028-a-plan-cant-change-its-own-edits.md)). Give the first op the finished
value instead:

- insert a function or class whole, and a list with its elements;
- set a table or list with everything in it, or set each key of a table on its own;
- fill a region with everything that belongs in it.

Setting the same key, region or definition twice is an error too: keep only the last.

Later ops can edit a file that the plan creates. If it's created with `Render` or `CreateFile`, they
can also edit what other ops put in it, since every run starts from the same file.

`AddDependency` needs a closer look. In a `pyproject.toml` without a `[project]` table, it's left
out with a warning, since the project may keep its dependencies elsewhere. If your plan also
creates `[project]`, do that first; the other way around is an error. Use one `SetKey` for each key,
and none for `dependencies`, which `AddDependency` creates:

```python
[
    ops.SetKey("pyproject.toml", "project.name", "acme"),
    ops.SetKey("pyproject.toml", "project.version", "0.1.0"),
    ops.AddDependency("pyproject.toml", "fastapi>=0.115"),
]
```

### Formatting

joinwright writes code as you give it, and doesn't sort imports. A project can have its formatter
run on the result, with
[`[tool.joinwright.format]`](showcase.md#7-formatting-generated-code), so don't spend effort on
matching its style.

## Reading the project

`ctx` gives read-only access to the project:

- `ctx.read("app/main.py")` is the file's text, or `None` if there's no such file.
- `ctx.exists("app/main.py")` says whether it's there. Like `read`, it's for files: a directory is
  an error.
- `ctx.glob("app/**/*.py")` lists files, sorted.
- `ctx.project` is the project's directory.

Use these instead of `open()`: they accept only paths inside the project. They show the project as
it was before the run, without the plan's own changes.

**Take care when a generator reads files it also writes.** After the first run it sees its own
output, and can decide differently.

### Numbered files

Numbered files are the usual case: "one more than the highest number" gives a new file on every
run. Look for the file an earlier run made first:

<!-- file: examples/showcase/authoring/.joinwright/generators/migration.py -->
```python
"""The migration generator. Run it with: joinwright run migration"""

from dataclasses import dataclass, field
from pathlib import PurePosixPath

from joinwright import Context, Plan, generator, ops


@dataclass
class Options:
    name: str = field(metadata={"help": "What it does, e.g. add_invoices."})


def migration_number(ctx: Context, name: str) -> str:
    last = 0
    for path in ctx.glob("migrations/[0-9][0-9][0-9][0-9]_*.sql"):
        number, _, existing = PurePosixPath(path).stem.partition("_")
        if existing == name:
            return number  # an earlier run made it
        last = int(number)  # glob returns them sorted
    return f"{last + 1:04}"


@generator("migration", options=Options)
def generate(opts: Options, ctx: Context) -> Plan:
    """Start the next database migration."""
    number = migration_number(ctx, opts.name)
    path = f"migrations/{number}_{opts.name}.sql"
    return Plan([ops.CreateOnce(ops.CreateFile(path, f"-- {opts.name}\n"))])
```

<!-- session: authoring -->
```console
$ joinwright run migration --name add_invoices
created  migrations/0002_add_invoices.sql

Created 1 file.
$ joinwright run migration --name add_invoices
Nothing to change; the project is already up to date.
$ joinwright run migration --name add_payments
created  migrations/0003_add_payments.sql

Created 1 file.
```

The names are compared whole. A check such as `path.endswith("invoices.sql")` would take
`0002_add_invoices.sql` for a migration named `invoices`.

## Running again

People run a generator again after it improved, or to add a second thing. joinwright compares each
file and edit with what it recorded in the manifest:

| Since the last run | The next run |
|---|---|
| Nothing changed | changes nothing |
| You changed the generator or template | updates what it generated |
| Someone changed a generated file, function or value by hand | stops, unless your output is the same; the user picks `--overwrite` or `--keep` |
| Someone deleted a generated file or line | leaves it out, with a warning the first time; `--restore` brings it back |

For you as the author, that means:

- **Generate files people won't edit, or use `CreateOnce`.** Hand edits to a `Render`ed file stop
  the next run that would change it. A `CreateOnce` file isn't recorded, so edits to it are never
  in the way, and later versions of your template never reach it.
- **A deleted `CreateOnce` file is created again**, since nothing remembers it. If your generator
  also does other things, running it again for those brings back a starter file that someone
  deleted on purpose.
- **Keep the generator's name.** Under a new name it's a different generator, and changes to files
  the old one made are conflicts.
- **Say which options make a separate setup**, with [`identity`](#choosing-the-identity).
- **Removing an op from a plan doesn't undo it.** The user gets a warning that lists what's no longer
  generated, and `joinwright prune` [removes it](#what-prune-removes), apart from what they changed, still
  use, or had before.
- **A changed statement replaces the old one only if it's clear that it's the same one.**
  [What replaces what](#what-replaces-what) has the table.

The showcase [shows each case](showcase.md#10-re-running-safely-the-manifest);
[ADR-0017](decisions/0017-regeneration-rules.md) has every rule.

### Choosing the identity

People also run a generator again with other options. `identity` says whether that changes what's there
or adds a second one:

| Your generator makes | `identity` | Then |
|---|---|---|
| One thing per project, such as a CI setup | `()` | every run is about the same setup |
| One thing per name, such as a route | `("name",)` | `--name users` is a second setup, and `--name users --size 2` changes the first |
| One thing per name and place | `("app", "name")` | both have to be the same |

- **Take the options that decide which files it makes**, usually those that are part of a path. An option
  that changes what's in them, such as `--strict`, doesn't belong there.
- **Don't change the default of an option in `identity`.** The manifest doesn't record options at their
  default, so the runs made with the old one would become runs with the new one, and be a different setup.
  The same goes for renaming it.
- **Without `identity`**, joinwright can't tell a changed option from a second setup. It stops at a value
  the earlier run set, and says what the user can do.

What a changed option does to what the earlier run of the setup made:

| Op | With other options |
|---|---|
| `CreateFile`, `Render` | The file is updated. If its path changed, the new one is created, with a warning about the old one |
| `CreateOnce` | Nothing, if the file exists |
| `SetKey`, `ReplaceRegion` | The value or block is updated |
| `InsertInto` a function or class | It's updated if its name is the same. Otherwise the new one is added, with a warning about the old one |
| `InsertInto` a statement | It's replaced if [it's clearly the same one](#what-replaces-what). Otherwise the new one is added, with a warning about the old one |
| `AddImport` | A name that now comes from elsewhere is replaced. Otherwise the new import is added, with a warning about the old one |
| `AppendToList`, `AppendToArray` | A requirement for the same package is replaced. Otherwise the new element is added, with a warning about the old one |
| `AddDependency` | It's added if the package isn't there, and otherwise left as it is |

If someone changed any of it by hand, the run stops, as in the table above.
[ADR-0030](decisions/0030-changing-the-options-of-an-earlier-run.md) has every rule.

### Repeating the runs

After you publish a new version, `joinwright regenerate` repeats every run that a project's manifest
records, with the options it had. `joinwright regenerate route --size 2` changes one option and keeps the
others. The showcase [shows both](showcase.md#15-changing-options-and-repeating-runs). It needs some care
from you:

- **Keep old options working.** A run whose option you removed or renamed, or that lacks a new required
  one, can't be repeated until the user says what they want. Give new options a default.
- **Use `CreateOnce` for a file that other generators edit**, such as an `app/main.py` that gets a line
  per route. With `Render`, their lines look like changes made by hand, and stop the run.
- **Look for files with `ctx.glob`, `ctx.exists` and `ctx.read`.** They show what earlier runs in the
  same `regenerate` make, before it's on disk. Code that opens files itself doesn't see that.
- **A run comes after the ones that create the files it edits**, but joinwright doesn't know what your
  generator only reads. If that's made by a later run, it takes a second `regenerate` to pick it up.
- **A generator that updates another one's code or templates** in `.joinwright/generators/` takes a second
  `regenerate` too, whatever the order: both are read from disk, and the new versions are only written at
  the end.
- **Runs that only use `CreateOnce` aren't repeated**, since nothing records them. Neither is a run whose
  every file and value another run took over.

[ADR-0031](decisions/0031-repeating-the-recorded-runs.md) has every rule.

## Changing your generator

Your next version runs in projects that have the output of the last one. Files, functions, classes, settings
and regions are updated in place, since they have a path, name, key or id. For the rest, joinwright has to
tell whether something new is a new version of something old.

### What replaces what

| Op | It takes the old one's place if |
|---|---|
| `InsertInto` an assignment | Both assign the same name |
| `InsertInto` a call | Both call the same function, and all positional arguments they share are the same. If only one has positional arguments, the other must have no arguments at all |
| `AddImport` | Both import the same name, from different places. It goes name by name |
| `AppendToArray` a requirement, in `project.dependencies`, `project.optional-dependencies`, `dependency-groups` or `build-system.requires` | Both are for the same package |

Everything else is added next to the old one, with a warning, and `joinwright prune` removes the old one. Some
examples:

| Old | New | |
|---|---|---|
| `limiter = Limiter()` | `limiter = Limiter(100)` | replaced |
| `app.include_router(users)` | `app.include_router(users, prefix="/v1")` | replaced |
| `setup()` | `setup(debug=True)` | replaced: the old one has no arguments |
| `from a import x, y` | `from a import x` and `from b import y` | `y` is replaced |
| `app.add_middleware(Cors)` | `app.add_middleware(Metrics)` | both: the first argument differs |
| `register(app, users)` | `register(app, billing)` | both: the second argument differs |
| `setup(debug=False)` | `setup(debug=True)` | both: they share no positional argument |
| `if debug:` with a line in it | the same `if` with another line | both: it's a block |
| `"E"` in `tool.ruff.lint.select` | `"B"` | both: it isn't a requirement |

It also has to be the only match, in the same file and with the same anchor, and still as joinwright wrote it.
And it isn't replaced if it uses something that's defined further down, since it would then run too early.

So, for a statement that may change later:

- **Put what identifies it first**, as a positional argument, and what may change in keywords.
- **Or insert a function**, which is always updated by its name, and a call of it that never changes.
- **Insert a constant that a function or class of yours needs at the start**, with `Module()` and
  `position="start"`. An updated definition stays where it is, so a new `LIMIT = 5` at the end of the file would be below
  `def g(n=LIMIT):`. joinwright then moves the function down, with a warning, or stops the run if something in
  between uses it. It's the same for a TypeScript `const`, class or enum, but not for a TypeScript `function`, which
  needs nothing until it's called.
- **Don't import a name that the file may have from elsewhere.** That stops the run, because the code that uses
  the name would change its meaning. An alias avoids it, as in `["Router as UsersRouter"]`.

[ADR-0034](decisions/0034-when-a-changed-statement-replaces-the-old-one.md) has every rule.

### Comments

Someone may add a comment inside a Python or TypeScript definition that your generator made, such as a function, a class or
a `const`. An update that would drop it stops the run instead, and says what to do.

- **Write the `# noqa`, `# type: ignore` or `// @ts-expect-error` that your code needs.** Otherwise each project adds its own, and has to put it
  back at every update. If you add one later, projects get it with the next `joinwright regenerate`, even if nothing else
  changed.
- **A new text for a comment is a change**, so `joinwright regenerate --check` fails in every project until someone runs
  `regenerate`. Where someone changed the comments, it's left alone without a word, until the code changes too.
- **It writes the whole function or class as you generate it**, as a change of the code does. If the project's formatter laid
  it out differently, that goes too, unless joinwright runs the formatter (`[tool.joinwright.format]`).
- **A comment right above a definition is updated with it**, but not once someone has changed it or written below it.
- **Don't make a class that others fill.** If a project puts a region with code in it, every run of yours stops. Use
  `CreateOnce` for the file, or leave the class to the project and insert methods with `Class(...)`.

[ADR-0037](decisions/0037-comments-that-someone-added-to-a-definition.md) has every rule.

### What `prune` removes

When your generator stops making something, or an option is turned off, the run only says so. `joinwright
prune` removes it if it's still as joinwright wrote it. The showcase
[shows both](showcase.md#16-removing-whats-no-longer-generated). What to tell your users, and to plan for:

- **It looks at one file at a time.** It leaves an import, function or variable that the same file still uses,
  but it can't know that another file imports it. The project's tests and type checker can.
- **It can't know about `CreateOnce` files.** Nothing records them, so it doesn't list them either.
- **It leaves dependencies**, since the project's own code may use them by now, and lists them once.
- **It leaves what `--overwrite` replaced.** If your `release.yml` took the place of the user's, it stays when the
  option is turned off, and theirs is only in Git. It's listed once, so that somebody looks at it.
- **It leaves empty tables and comments.** An empty table can mean something, such as `workflow_dispatch: {}`.
- **In projects that used 0.1.0 or 0.2.0, look at `--dry-run` first.** Those versions didn't record what was
  there before joinwright, so `prune` may remove an import or setting that was the user's.

[ADR-0032](decisions/0032-removing-whats-no-longer-generated.md) has every rule.

### Checking projects in CI

`joinwright regenerate --check` fails if a project isn't what its generators make now, and `joinwright status
--check` if someone changed generated code by hand
([showcase](showcase.md#18-checks-for-ci-and-pre-commit)). For the first, the output of your generator has to
be the same every time, on every machine: no dates, random values or absolute paths
([more](#when-a-second-run-changes-something)). A release that changes the output fails that check in every
project until someone runs `joinwright regenerate`, so say so in your changelog.

## Testing

`joinwright.testing` has what the tutorial's tests use:

- `Project(tmp_path, files)` is a temporary project, empty except for `files`, which maps paths to
  text. If your generator edits or reads files, put them there, or copy a real project's files
  into `tmp_path` first, as the tutorial does. It's an ordinary class, not a pytest fixture, but a
  fixture is a good place to create one.
- `generators_from=ROOT` finds project-local generators in your real project.
- `project.run(name, options=...)` runs a generator and returns the result, with `changed_paths`,
  `diff` and `warnings`. Unlike `joinwright.run()`, it writes the files by default.
- `project.read(path)` and `project.write(path, text)` read and change files, for example to make
  a hand edit before a second run.
- `project.assert_idempotent(name, options=...)` runs the generator, and checks that a second run
  would change nothing.
- `project.python("-m", "pytest")` runs the project's own tests, or any other Python command. That
  the generated code works is the most useful thing to test.
- `assert_snapshot(text, path)` compares text with a saved file, also called a golden file. Set
  `JOINWRIGHT_UPDATE_SNAPSHOTS=1` to write the file, and review it before you commit it.

These are the tests of the [`migration`](#numbered-files) generator. `files` gives it migrations to
count, and the last test makes a hand edit:

<!-- file: examples/showcase/authoring/.joinwright/tests/test_migration_generator.py -->
```python
"""Tests for the migration generator.

Run them with: pytest .joinwright/tests
"""

from pathlib import Path

import pytest

from joinwright.testing import Project

ROOT = Path(__file__).parents[2]  # the project whose generators to test
OPTIONS = {"name": "add_invoices"}


@pytest.fixture
def project(tmp_path: Path) -> Project:
    """A project that already has two migrations."""
    files = {
        "migrations/0001_add_users.sql": "-- users\n",
        "migrations/0002_add_teams.sql": "-- teams\n",
    }
    return Project(tmp_path, files, generators_from=ROOT)


def test_takes_the_next_number(project: Project) -> None:
    result = project.run("migration", options=OPTIONS)
    assert result.changed_paths == ("migrations/0003_add_invoices.sql",)


def test_a_second_run_changes_nothing(project: Project) -> None:
    project.assert_idempotent("migration", options=OPTIONS)


def test_an_edited_migration_is_left_alone(project: Project) -> None:
    project.run("migration", options=OPTIONS)
    project.write("migrations/0003_add_invoices.sql", "-- edited\n")
    project.run("migration", options=OPTIONS)
    assert project.read("migrations/0003_add_invoices.sql") == "-- edited\n"
```

<!-- session: authoring -->
```console
$ pytest -q .joinwright/tests | sed 's/ in .*//'
...                                                                              [100%]
3 passed
```

**What to check in a longer file:** the parts your generator fills in, with `in` or `startswith`, as
in `assert "- **Phase:** 8\n" in text`. The rest is fixed text from the template, and checking it
only means changing it in two places. Use a snapshot when the exact layout matters, as in generated
code, or for `result.diff`, which shows every change at once. A snapshot can't contain today's date.

### When a second run changes something

`assert_idempotent` shows what would change. The usual causes:

- The generator [reads its own output](#reading-the-project).
- The output has today's date, a random value or anything else that differs between runs. Make it
  an option instead.
- The ops are [in the wrong order](#order), so an early one only works once a later one has run.
- An op edits what an earlier op in the plan [inserted or set](#order).
- Two ops want different things in the same place, such as two values for one key.

One cause it can miss: a `set` of strings can come out in a different order each time Python
starts, but not within one test. Use `sorted()`.

### Running the tests

Plain `pytest` skips directories that start with a dot, so name the directory, also in CI:

```yaml
- run: uv run pytest
- run: uv run pytest .joinwright/tests
```

The `pytest.ini` in that directory keeps the project's pytest settings, such as a coverage gate,
out of these tests.

The environment needs joinwright, with the `yaml` or `typescript` extra if the generator edits such
files. In a project that uses uv:

```bash
uv add --dev joinwright   # or 'joinwright[yaml]'
```

In any other project, or to leave its dependencies alone:

```bash
uvx joinwright run route --help
uvx --with joinwright pytest .joinwright/tests
```

The last command's environment has only joinwright and pytest. Tests that run the project's own
code, as the tutorial's do, need the project's environment.

## Publishing

A generator in `.joinwright/` belongs to one project. To use it in several, move it into a
package. [`examples/joinwright-fastapi`](../examples/joinwright-fastapi) is a complete one.

```text
joinwright-acme/
├── pyproject.toml
├── sample-app/              a project to run the generator on
├── src/joinwright_acme/
│   ├── __init__.py
│   ├── route.py             the generator, unchanged
│   └── templates/
│       └── route.py.j2
└── tests/
    └── test_route.py
```

The entry point is how joinwright finds it:

```toml
[project]
name = "joinwright-acme"
version = "0.1.0"
description = "joinwright generators for Acme's services."
requires-python = ">=3.13"
dependencies = ["joinwright>=0.2"]

[project.entry-points."joinwright.generators"]
route = "joinwright_acme.route:generate"

[dependency-groups]
dev = ["pytest"]

[build-system]
requires = ["uv_build>=0.13.10,<0.14.0"]
build-backend = "uv_build"
```

- **Names:** call the package `joinwright-<something>`. The name left of the `=` must be the
  generator's own, the one in `@generator("route")`. The right side is the module and the decorated
  function.
- **joinwright's version:** require the oldest one that has what you use, without an upper limit. Here
  that's `joinwright>=0.2`, which added `identity`. Before something you
  use is removed or changed, a release normally still has it, with a `DeprecationWarning` that pytest
  shows. The exception is a change where the old and the new way can't both work: it comes without a
  warning, in a minor release, under *Breaking* in the changelog
  ([ADR-0029](decisions/0029-the-public-api-and-what-stays-stable-in-0-x.md)). Import only from modules whose name doesn't start with `_`.
- **Extras:** if the generator edits YAML or TypeScript files, depend on `joinwright[yaml]` or
  `joinwright[typescript]`, so your users don't have to.
- **Delete the project-local copy** once the package is installed. If both are there, the local
  one runs.

In the tests:

- Leave out `generators_from`, and pass the generator itself:
  `from joinwright_acme.route import generate`, then `project.run(generate, options=OPTIONS)`.
- Run it by name in one test, `project.run("route", ...)`. That checks the entry point.
- Copy `sample-app/` into `tmp_path` instead of the real project. Keep it out of `tests/`, or
  pytest collects the sample app's tests with yours. The dev dependencies need whatever its tests
  import, here `fastapi` and `httpx2`.

`uv build` makes the package, templates included, and `uv publish` uploads it. The package has to
be in the same environment as joinwright:

```bash
uv add --dev joinwright-acme                                  # in a project
uvx --from joinwright --with joinwright-acme joinwright list  # without installing
```

### Operations of your own

If no op does what you need, a package can bring one, with an edit backend that applies it. This one sets a variable in a
`Dockerfile`:

```python
# src/joinwright_acme/docker.py
from dataclasses import dataclass

from joinwright import Operation
from joinwright.errors import ConflictError


@dataclass(frozen=True)
class SetEnv(Operation):
    path: str
    name: str
    value: str


class DockerBackend:
    name = "docker"
    extensions = ("*",)  # for a file without an extension; otherwise e.g. (".hcl",)

    def supports(self, op: Operation) -> bool:
        return isinstance(op, SetEnv)

    def validate(self, source: str, path: str) -> None:
        """Nothing here can fail to parse."""

    def apply(self, source: str, op: SetEnv) -> str:
        lines = source.split("\n")  # not splitlines(), which also splits inside a line
        found = _find(lines, op)
        if any(lines[index] != _line(op) for index in found):
            raise ConflictError(f"{op.name} has another value in {op.path}")
        if found:
            return source
        if source and not source.endswith("\n"):
            source += "\n"
        return f"{source}{_line(op)}\n"

    def identity(self, op: SetEnv) -> str:
        return f"variable {op.name!r}"

    def replace(self, source: str, old: SetEnv, new: SetEnv) -> str:
        lines = source.split("\n")
        found = _find(lines, new)
        if not found:
            raise ConflictError(f"{new.path} has no {new.name}")
        # The one that was recorded, or whatever is there.
        index = lines.index(_line(old)) if _line(old) in lines else found[0]
        lines[index] = _line(new)
        return "\n".join(lines)

    def remove(self, source: str, op: SetEnv) -> str:
        lines = source.split("\n")
        lines.remove(_line(op))  # it's there: apply() is asked first
        return "\n".join(lines)


def _line(op: SetEnv) -> str:
    return f"ENV {op.name}={op.value}"


def _find(lines: list[str], op: SetEnv) -> list[int]:
    return [i for i, line in enumerate(lines) if line.startswith(f"ENV {op.name}=")]
```

```toml
[project.entry-points."joinwright.backends"]
docker = "joinwright_acme.docker:DockerBackend"
```

The last three methods are optional, and say what happens when a generator changes the value:

| With | A changed operation |
|---|---|
| `identity()` and `replace()` | Is updated in place, as a `SetKey` is, also with `--overwrite` and `--keep` |
| `same_thing()` and `replace()` | Replaces the old one, as [a statement does](#what-replaces-what). For lines that have no name, such as a `RUN` |
| Neither pair | Is a conflict, or a second line next to the old one |

`remove()` is for `joinwright prune`. Versions before 0.3 ignore `replace()`, `same_thing()` and `remove()`,
so a package that counts on them should require `joinwright>=0.3`.

- **`apply()` should raise a `ConflictError` if there's another value**, as here. If it adds a line instead, joinwright can't tell a
  value that someone changed by hand from one they removed, and skips it.
- **The identity has to say everything that tells two things apart.** If each build stage can have its own `PORT`, it needs the
  stage, as in `variable 'PORT' in stage 'build'`. Without it, a second setup of the generator, for another stage,
  replaces the first one's value, with only a warning.
- **`replace()` replaces whatever has the identity.** With `--overwrite`, `old` may not be in the file as it was made. If
  nothing has the identity, or it can't be replaced, raise a `ConflictError` with the reason. joinwright checks with `apply()` that
  the new version is in the file afterwards.

The operation has to be a dataclass with simple fields, since the manifest records them.
[ADR-0038](decisions/0038-updating-a-packages-operations-in-place.md) has every rule for updates, and
[ADR-0014](decisions/0014-edit-backends.md) those for backends.
