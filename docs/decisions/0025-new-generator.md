# 0025: `joinwright new-generator`

- **Status:** Accepted (maintainer decisions in PR #20)
- **Date:** 2026-12-23
- **Phase:** 7

## Context

Starting a generator means knowing where the file goes, what `@generator` needs, where
templates are found and how to test it. One command should give an author something that works
and that they can change.

## Decision

`joinwright new-generator NAME` creates a project-local generator. For `service`:

| File | What |
|---|---|
| `.joinwright/generators/service.py` | The generator: a `--name` option and one `Render` |
| `.joinwright/generators/templates/service.txt.j2` | Its template |
| `.joinwright/tests/test_service_generator.py` | Two tests that pass: what it creates, and that a second run changes nothing |
| `.joinwright/tests/pytest.ini` | Shared by the project's generators; see below |

### What it writes

- **It works before it's changed**, so a test that fails later is about the author's change. It
  links to the authoring guide instead of listing the ops.
- **The function is always `generate` and its options `Options`.** Named after the generator,
  `class` wouldn't be valid Python, and `ops` would hide the module the function uses.
- **Files are named after the generator as it is**, hyphens included (`docker-compose.py`).
  Nothing imports them by name.

### Tests in `.joinwright/tests/`

- **Not in `generators/`**, where discovery runs every `*.py` file, and **not in the project's
  `tests/`**, whose environment would then need joinwright.
- **The name ends in `_generator`**, because pytest can't collect two files with the same name
  from directories without `__init__.py`.
- **`pytest.ini` has only an empty `[pytest]` section** (and a comment), so pytest uses that
  directory as its root. Otherwise the project's own setup applies: a coverage gate fails the
  tests, `addopts` may need plugins that aren't installed, and a root `conftest.py` may import
  what isn't. It's created with [`CreateOnce`](0024-create-once.md), so later scaffolds leave it
  as it is, even if it was edited.
- **They're run with `pytest .joinwright/tests`**, or
  `uvx --with joinwright pytest .joinwright/tests` where the project's environment doesn't have
  joinwright. The scaffolded test's docstring says both.

### How it behaves

- **Its own command**, using the ops and engine but not listed by `joinwright list`. It takes
  `run`'s `--dry-run`, `--project`, `--no-local`, `--no-format` and `--debug`.
- **Nothing is recorded in the manifest.** The files are meant to be edited; recorded, they'd be
  "changed by hand" from the first edit on. So `--keep`, `--overwrite` and `--restore` aren't
  offered.
- **It never replaces a file.** If a file other than `pytest.ini` exists with different content,
  it's a conflict (exit `3`). The hint is to choose another name or move the file, not to
  delete it: it may define another generator.
- **A name the project's generators already use is a conflict** (exit `3`), in whichever file it
  is, because two local definitions of a name disable both
  ([ADR-0008](0008-generator-discovery.md)). A built-in's or a package's name is allowed, with
  the usual warning. A local file that fails to load may define the name, so its "could not
  load" warning is printed. With `--no-local`, only the file names are checked.
- **An invalid name is a usage error** (exit `2`).
- **After a real run it says what to do next:** "Try it with 'joinwright run service --help',
  and test it with 'pytest .joinwright/tests'." With `--project`, the commands include it,
  quoted for a shell if needed. A run that changes nothing doesn't say it.

## Alternatives considered

- **A skeleton with TODOs, or one showing every op.** There'd be nothing to run, or a copy of the
  guide's table that goes out of date in people's projects.
- **A built-in that `joinwright run new-generator` finds.** Two ways to do one thing, and a row in
  every project's list.
- **Scaffolding an installable package** (`--package`). It would have to choose a build backend
  and layout, which `uv init --lib` does. The guide covers moving a generator into a package.

## Consequences

- A plain `pytest` skips hidden directories, so CI needs a step for `.joinwright/tests`.
- It depends on `CreateOnce`, which is added in the same PR.
