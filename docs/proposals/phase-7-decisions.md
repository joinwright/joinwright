# Phase 7 decisions brief

**Status:** decided in the review of #20, except the details of D10, which the review asked for.
Each decision becomes an ADR (or a design update), and this file is deleted before this PR merges.
What it looks like to a generator author is in [`phase-7-mockups.md`](phase-7-mockups.md).

Phase 7 is for someone who isn't us: they should be able to start a generator with one
command, test it without writing helpers, and find out which op to use from one page. Phase 6
showed what's missing. The `fastapi-router` tests needed about 40 lines of helpers before the
first test, and picking the ops was the first thing that got in the way.

Each decision has options and a recommendation, then a **Decision** line for you. Answer in
review comments or in chat, e.g. "D1 A, D4 B but …".

| # | Decision | Recommendation |
|---|---|---|
| [D1](#d1-what-joinwrighttesting-is) | What `joinwright.testing` is | A plain `Project` class; no pytest plugin or fixtures |
| [D2](#d2-running-a-generator-in-a-test) | Running a generator in a test | `project.run(...)`, like `joinwright.run()`, by name or by object |
| [D3](#d3-assertions) | Which assertions it has | Idempotency, snapshots, and running the generated project's own tools |
| [D4](#d4-where-a-scaffolded-test-goes) | Where a scaffolded test goes | `.joinwright/tests/test_<name>_generator.py` |
| [D5](#d5-what-new-generator-writes) | What `new-generator` writes | A small generator that works, its template, and two passing tests |
| [D6](#d6-how-new-generator-behaves) | How `new-generator` behaves | Not recorded in the manifest; stops if the project already has that name |
| [D7](#d7-scaffolding-a-package) | Scaffolding an installable package | Not now; the guide covers it |
| [D8](#d8-the-authoring-guide) | The authoring guide | One page, with its code and output checked in CI |
| [D10](#d10-files-that-are-only-a-starting-point) | Files that are only a starting point (from review) | A `CreateOnce` op: create it if it isn't there, never record it |
| [D9](#d9-your-generator-and-the-checkpoints) | Your generator, and how the phase is split | You write `adr` by following the guide; four PRs |

**How the recommendations were checked:** I built a throwaway version of `Project` and
`new-generator` outside the repository, ran it on the showcase's `starter` project, and ran
part of the `fastapi-router` tests on it. "Tested" below means that. None of it is in this PR.

Clear-cut parts, not up for decision unless you disagree:

- `joinwright.testing` is public API, typed and documented like the rest. `import joinwright`
  doesn't import it.
- joinwright's own `snapshot` fixture is replaced by the public helper (D3), and the
  `fastapi-router` and `license` tests move to `Project`. Engine and backend tests stay as they
  are: they test the layer below.
- The guide covers what you asked for in Phase 6: the "what do I use?" table with every op, and
  when op order matters. It also has the Phase 2 note on generators that read their own output.
- The guide suggests naming packages `joinwright-<something>`. What a version range for
  joinwright should be waits for the stability promise in Phase 9.

---

## D1. What `joinwright.testing` is

The plan says "fixtures for temporary projects".

- **A. A plain class, `Project(tmp_path, files)`** (recommended). A test creates it from
  pytest's own `tmp_path`. It needs no `conftest.py`, works in any test runner, and gives editors
  and mypy a real type. A package that wants a fixture writes a three-line one.
- **B. A pytest plugin that loads by itself** wherever joinwright is installed, with a
  `joinwright_project` fixture. Tests save one line. But the plugin loads in every pytest run of
  every project that has joinwright installed, whether or not it tests generators. It must also
  import joinwright only inside the fixture: imported when the plugin loads, joinwright is loaded
  before coverage starts measuring, and `plan.py` drops from 100% to 39% in our own report.
- **C. Fixtures to import**, `from joinwright.testing import project`. Tested: ruff reports the
  import as unused and the test's argument as a redefinition (F401, F811), in every test file.

> **Decision:** A.

---

## D2. Running a generator in a test

```python
result = project.run("service", options={"name": "invoices"})
```

- **a. The arguments of `joinwright.run()`**, without `project` (recommended), returning the
  same `Result`. One difference: `dry_run` defaults to `False`, since the project is temporary.
  **B.** Options as keyword arguments, `project.run("service", name="invoices")`. Shorter, but an
  option called `dry_run` or `restore` would clash.
- **b. By name or by object** (recommended). A package's test can pass the generator it imports
  (`project.run(router, ...)`), with no entry point needed. A project-local generator isn't
  importable, so its test uses the name.
- **c. `Project(tmp_path, generators_from=ROOT)`** says whose `.joinwright/generators/` a name is
  looked up in (recommended), since the temporary project has none. The scaffolded test fills it
  in. **B.** Copy the generators into the temporary project: they'd then show up among its files.
  **C.** Search upwards from the current directory: the result would depend on where pytest was
  started.

`Project` also has `root`, `read(path)` and `write(path, text)`. An existing directory, like the
FastAPI sample app, is copied with `shutil.copytree` and passed as `Project(copy)`.

> **Decision:** a, b and c as recommended.

---

## D3. Assertions

- **a. `project.assert_idempotent(generator, options=...)`** (recommended). It runs the generator,
  then does a dry run, and fails if that would change a file or the manifest, or gives a warning
  the first run didn't. The failure shows the diff, the new warnings, or that only the manifest
  would change. Tested: it catches a generator that reads its
  own output, and the `AddDependency` before `[project]` case from #19. **B.** Check this in every
  `project.run()`. Nobody could forget it, but a test about something else would then fail for
  this reason.
- **b. `assert_snapshot(text, path)`** (recommended): compares text, such as `result.diff`, with a
  file next to the test. `JOINWRIGHT_UPDATE_SNAPSHOTS=1` writes the files, as in our own tests
  today. **B.** Leave snapshots to `syrupy` or `inline-snapshot`. Both work on `result.diff`
  already, but authors would need to pick and learn one, and we'd keep our private helper.
- **c. `project.python("-m", "pytest")`** (recommended): runs Python in the project and fails with
  its output if the command fails. The best test of a generator is that the code it writes passes
  its own tests, and `fastapi-router` needed a 15-line helper for it, mostly to keep the outer
  pytest's and coverage's settings out. **B.** Leave it out, and show the helper in the guide.
- **d. `Project` finds the environment's tools** (from review). The directory of the Python running
  the tests goes first on `PATH` for the project's formatter and for `project.python()`, and only
  for them. Otherwise `.venv/bin/pytest`, without activating the environment, fails with a
  `FormatError` for any project that formats with ruff. Tested.

> **Decision:** a, b and c as recommended, with d added.

---

## D4. Where a scaffolded test goes

It can't go next to the generator: discovery runs every `.joinwright/generators/*.py`, so a test
there would run on every `joinwright list`.

- **A. `.joinwright/tests/test_<name>_generator.py`** (recommended). Everything about the
  project's generators stays in one directory, and it works in projects that have no Python
  tests. pytest skips hidden directories, so the project's own `pytest` run doesn't include it,
  and doesn't start needing joinwright. **The catch:** you run it with `pytest .joinwright/tests`,
  and CI needs a step for it. The scaffolded file and the guide both say so.
- **B. The project's `tests/`.** It runs with everything else, but then the project's test
  environment needs joinwright, or the whole suite fails to collect. We'd also have to guess
  where a project keeps its tests.

**The project's own pytest setup** (from review) would apply to these tests: a coverage gate fails
them, `addopts` may need plugins that aren't there, and a root `conftest.py` may import what isn't
installed. So the scaffold also writes `.joinwright/tests/pytest.ini` with an empty `[pytest]`
section, which makes pytest use that directory as its root. Tested with all three, and with a
`pytest.toml` in the project. The file is shared, so a later `new-generator` leaves it as it is.

The name ends in `_generator` because pytest stops with an "import file mismatch" when two
directories without `__init__.py` both have a `test_service.py`, and a `service` generator may
well sit in a project with its own `tests/test_service.py`.

> **Decision:** A, with the `pytest.ini`.

---

## D5. What `new-generator` writes

Four files for `joinwright new-generator service`, shown in full in the
[mockups](phase-7-mockups.md#1-scaffolding-a-generator).

- **a. A generator that works as it is** (recommended): one `--name` option, and one template
  rendered to `<name>.txt`. The tests pass before you change anything, so if one fails later, you
  know it was your change. **B.** A skeleton with an empty plan and TODOs: less to delete, but
  nothing to run. **C.** Comments showing every op: that's the guide's table, and a copy would go
  out of date in people's projects. The file links to the guide instead.
- **b. The function is always called `generate`, and its options `Options`** (recommended).
  Naming the function after the generator breaks for some names: `class` isn't valid Python, and
  a function called `ops` hides the module it uses. The name people see is the one in
  `@generator("service")`.
- **c. Only a name** (recommended). No questions and no flags for what to include.
- **d. Files are named after the generator as it is,** hyphens included (from review):
  `docker-compose.py`, `docker-compose.txt.j2` and `test_docker-compose_generator.py`. Nothing
  imports them by name. Tested with pytest, ruff and mypy.

> **Decision:** a, b and c as recommended, with d added.

---

## D6. How `new-generator` behaves

The plan says it's "itself implemented as a joinwright generator". It takes `run`'s `--dry-run`,
`--project`, `--no-local`, `--no-format` and `--debug`.

- **a. Its own command, not listed by `joinwright list`** (recommended). It uses the same ops and
  engine as any generator. **B.** Also a built-in that `joinwright run new-generator` finds: two
  ways to do one thing, and an extra row in every project's list.
- **b. Its files aren't recorded in the manifest** (recommended). They're a starting point that
  you're meant to edit. Tested: if they're recorded, `joinwright status` says "changed by hand"
  after your first edit, for good, and a second `new-generator` offers to overwrite your work. Not
  recorded, a second run stops because the file exists. The flags about hand edits (`--keep`,
  `--overwrite`, `--restore`) aren't offered.
- **c. Stop if the project already has a generator of that name** in any file (exit `3`;
  recommended). Tested: without this check, both are "defined twice", so the one that worked
  before stops working. A name used by a built-in or a package is allowed, since replacing those
  is a feature (ADR-0008), with the usual warning. With `--no-local` the project's generators
  aren't loaded, so only the file names are checked. If a generator file fails to load, its names
  are unknown, so the usual "could not load" warning is printed.

> **Decision:** a, b and c as recommended.

---

## D7. Scaffolding a package

- **A. Project-local generators only** (recommended), as the plan says. The guide has a section
  on moving a generator into a package: the `pyproject.toml`, the entry point, and what changes
  in the tests. `examples/joinwright-fastapi` is the complete example.
- **B. `joinwright new-generator --package`** as well. It would have to choose a build backend, a
  layout and a Python version for people, which `uv init --lib` already does. If the guide's
  section turns out to be tedious, that's the reason to add it (roadmap).

> **Decision:** A.

---

## D8. The authoring guide

An outline is in the [mockups](phase-7-mockups.md#6-the-authoring-guide).

- **a. One page, `docs/authoring.md`** (recommended): a short tutorial first, then reference
  sections to look things up in. **B.** Separate tutorial and reference pages: worth it once
  there's a docs site (roadmap).
- **b. The tutorial builds a small `route` generator, from the scaffold to tested**
  (recommended), and uses `fastapi-router` as the finished, packaged version. **B.** Build all of
  `fastapi-router` in the tutorial: the reader meets packaging before they have a working
  generator.
- **c. Its code and output are checked in CI** (recommended). `update_showcase.py` learns to
  handle more than one document, and to fill a code block from a file under `examples/`. The
  phase's *Done when* is that following the guide works, and this keeps it true. **B.** Write it
  by hand: less script, but the first API change makes it wrong without anyone noticing.

> **Decision:** a, b and c as recommended.

---

## D10. Files that are only a starting point

From the review: D6b's reasons apply to any generator whose output is meant to be edited, such as
`adr`. Today, rendering such a file again is a hand edit (exit `3`), and leaving the op out when
the file exists warns that it's "no longer generated".

- **A. An op that wraps the one that creates the file** (recommended):
  `ops.CreateOnce(ops.Render("adr.md.j2", path, title=...))`. If the file isn't there, it's
  created; if it is, it's left alone. Either way it isn't recorded, there's no warning, and
  `status` doesn't list it.
- **B. `once=True` on `CreateFile` and `Render`.** `Render`'s keywords are the template's
  variables, so no template could have a variable called `once`.
- **C. Record it with a mark**, so a file you deleted isn't created again. More for the manifest
  and `status` to explain, about files joinwright has no further say in.

The catch with A: a file that's there for another reason is also left alone, silently. Where that
would be a mistake, plain `Render` still stops with a conflict, which is what `new-generator`
wants for its own files. It uses `CreateOnce` for `pytest.ini`.

> **Decision:** add it, in the PR that adds `new-generator`. The shape (A) is my recommendation, for review.

---

## D9. Your generator, and the checkpoints

- **a. When you write it.** **A.** After the guide is drafted, by following it (recommended). You
  wrote two generators with no guide, so you'd notice what it leaves out, and it's the closest we
  get to testing the *Done when*. **B.** As soon as `new-generator` exists, before the guide.
- **b. What it is.** **A.** `adr`, project-local in this repository (recommended):
  `joinwright run adr --title "Testing helpers"` adds `docs/decisions/0023-testing-helpers.md`
  from the template. It's small, we'd use it, and it has a real trap: the next number comes from
  the files already there, so a simple version adds another file on every run. **B.**
  `license-header` from the roadmap: more ops and many files, but it needs per-language comment
  rules, and is closer to a phase of its own. **C.** Something you need elsewhere.
- **c. Four PRs** (recommended):
  1. **`(1/4)`**: this brief and the mockups, no code. The answers become ADRs and design updates
     here.
  2. **`(2/4)`**: `joinwright.testing`, and our own tests moved to it.
  3. **`(3/4)`**: `joinwright new-generator`, and its showcase section.
  4. **`(4/4)`**: `docs/authoring.md` and its CI check; then you write `adr` on that branch, and
     the guide gets fixed where it let you down.

> **Decision:** a: A. b: `adr`, once D10 is settled. c: four PRs.
