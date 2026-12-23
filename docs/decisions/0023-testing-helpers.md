# 0023: `joinwright.testing`: a `Project` class for generator tests

- **Status:** Accepted (maintainer decisions in PR #20)
- **Date:** 2026-12-23
- **Phase:** 7

## Context

Testing a generator means running it on a temporary project, looking at the result, and
checking that a second run changes nothing. The `fastapi-router` tests (Phase 6) needed about
40 lines of helpers for that, which every author would write again. The plan asked for
fixtures, a helper that runs a generator, snapshots and an idempotency assertion.

## Decision

`joinwright.testing` is public API. It has `Project` and `assert_snapshot`, and doesn't depend
on pytest. `import joinwright` doesn't import it.

### `Project(root, files=None, *, generators_from=None)`

- **A plain class**, made from pytest's `tmp_path` or any directory. `files` maps paths to the
  text to write there first. An existing project is copied with `shutil.copytree` and passed
  as `root`. It also has `root`, `read(path)` and `write(path, text)`, which keep text exactly
  as it is, line endings included, and don't leave the project, also not through a symlink.
- **`run(generator, *, options=None, dry_run=False, ...)`** takes `joinwright.run()`'s other
  arguments and returns its `Result`. Only `dry_run`'s default differs, since the project is
  temporary. `generator` is a name, or a `Generator` object, which needs no entry point.
- **`generators_from`** is the project whose `.joinwright/generators/` a name is looked up in.
  It defaults to `root`. A project-local generator can't be imported, so its tests need this.
  A directory without `.joinwright/generators` is a `ValueError`, since counting parents wrong
  (`Path(__file__).parents[2]`) is an easy mistake.
- **`assert_idempotent(generator, *, options=None)`** runs the generator, then does a dry run.
  It fails if that would change a file or the manifest, or gives a warning the first run
  didn't. A warning that both runs give is fine (`AddDependency` on a Poetry project,
  [ADR-0022](0022-add-dependency.md)). The message has the diff, the new warnings, or says that
  only the manifest would change. If the second run fails, the message has its error; an error
  in the first run is raised as it is. It doesn't guess at causes; the authoring guide lists them.
- **`python(*args)`** runs the tests' Python in the project and returns its output. It fails
  with the output if the command fails or takes longer than `timeout=` (60 seconds). pytest's
  and coverage's environment variables and `JOINWRIGHT_UPDATE_SNAPSHOTS` are removed, so the
  project's own tests run as its developers would run them.
- **The environment's tools are found.** The directory of the running Python goes first on
  `PATH` for the project's formatter commands and for `python()`. Without that,
  `.venv/bin/pytest` in an environment that isn't activated fails with a `FormatError` in any
  project that formats with ruff. It's set for those processes only; `os.environ` isn't
  changed.  ### `assert_snapshot(text, path)`  Compares `text`, such as `result.diff`, with
  the file at `path`, byte for byte. With `JOINWRIGHT_UPDATE_SNAPSHOTS=1` it writes the file
  instead (empty or `0` is off). A mismatch shows a diff and names
the variable. It replaces the `snapshot` fixture in joinwright's own tests.

## Alternatives considered

- **A pytest plugin with fixtures.** It would load in every pytest run of every project that
  has joinwright installed, to save one line per test. It could also only import joinwright
  inside the fixture: imported when the plugin loads, it's there before coverage starts, and
  joinwright's own coverage is misreported.
- **Fixtures to import into tests.** ruff reports the import as unused and the argument as a
  redefinition (F401, F811).
- **Options as keyword arguments of `run()`.** An option called `dry_run` or `restore` would
  clash.
- **Copying the generators into the temporary project**, or searching upwards from the current
  directory. The first puts them among the project's files; the second depends on where
  pytest was started.
- **Checking idempotency in every `run()`.** A test about something else would fail for this.
- **Leaving snapshots to `syrupy` or `inline-snapshot`.** They work on `result.diff`, but an
  author would have to choose one, and joinwright would keep a private helper.

## Consequences

- A package that wants a fixture writes its own around `Project`, in about three lines.
- `CommandFormatter` takes the environment to run its commands in (`env`).
- joinwright's tests of generators (`license`, `fastapi-router`) use these helpers. Its engine
  and backend tests stay on the layer below.
