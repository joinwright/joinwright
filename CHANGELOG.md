# Changelog

All notable changes to joinwright are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project aims to follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html) (in 0.x, a minor release may
change the API, as [ADR-0029](docs/decisions/0029-the-public-api-and-what-stays-stable-in-0-x.md) says).

## Unreleased

### Added

- `ops.AddImport` works on TypeScript files (`.ts`, `.tsx`, `.mts`, `.cts`), with the new
  `typescript` extra (`pip install 'joinwright[typescript]'`, which installs tree-sitter).
  `"default as React"` imports a module's default export, `"type User"` only a type, and
  `"node:path as path"` the whole module. Names join an import of the same module that's there,
  and new imports follow the file's quotes and semicolons. A name the file already
  imports from elsewhere, or declares itself, is a conflict.
- `ops.InsertInto` and `ops.AppendToList` work on TypeScript files too, with the same anchors as in
  Python. `Function("f")` also finds `const f = () => { ... }`, and `Class("A").function("f")` a
  method. Inserting a declaration whose name the file already declares or imports is a conflict.
- A plan in which an op edits what an earlier op inserted or set is now an error on the first run.
  Before, the second run took it for a change made by hand. Give the first op the finished code or
  value instead. Setting the same key, region or definition twice in a plan is an error as well,
  though such plans used to work: keep only the last. So is an `AddDependency` before the op that
  creates `[project]`, which only the second run would have made.
- Other edits no longer land inside a marked region: code for the end of a file goes below a region
  there, and imports go above or below one. Before, the region's next update stopped at that code, or
  removed it.
- The public API is `joinwright` and its modules `ops`, `anchors`, `errors`, `testing` and `backends`.
  All others now start with `_`. `Formatter`, `OnHandEdit` and `GeneratorFunction` are new in
  `joinwright`; `BackendRegistry` and `ENTRY_POINT_GROUP` are gone from `joinwright.backends`, and
  `module_file` and `default_templates_dir` from `Generator`.
  [ADR-0029](docs/decisions/0029-the-public-api-and-what-stays-stable-in-0-x.md) says what stays stable between releases.
- `joinwright show` no longer names the module of a built-in generator.
- Replacing a YAML mapping or list, or a TOML `[table]`, keeps the blank lines and comments below it,
  and the `BEGIN` marker of a region there. Before, they were deleted with the old value.
- More errors say what to do: an op used on the wrong type of file, an anchor that isn't one, a
  forgotten `return`, a list inside a plan, a `Path` object as a path, options that aren't a
  dataclass, a generator file that doesn't load or has no `@generator`, and an invalid
  `pyproject.toml`. A function that doesn't take `(opts, ctx)` is an error when it's defined. A name
  too long for the file system no longer ends in a traceback, and `sys.exit()` in a generator, its
  options or a template is an error instead of ending joinwright without a message. So is any other
  failure in a template, instead of a traceback.
- Edit backends can define `describe(op)`, to show an edit in the file's language in messages
  and `joinwright status`.
- [Writing a generator](docs/authoring.md), a guide: which op to use for what, a tutorial, and
  how to test and publish a generator.
- `joinwright new-generator NAME` creates a generator in the project's
  `.joinwright/generators/`, with a template, and tests in `.joinwright/tests/`. It works
  before it's changed. It never replaces a file or a generator the project already has.
- `ops.CreateOnce(op)`, around a `CreateFile` or `Render`, for files people are meant to edit.
  It creates the file if it isn't there, and otherwise leaves it alone, whatever is in it. The
  file isn't recorded in the manifest.
- `joinwright.testing`, helpers for testing generators. `Project(tmp_path, files)` runs a
  generator in a temporary project; its `assert_idempotent()` checks that a second run
  changes nothing, and `python()` runs the project's own tests. `assert_snapshot(text, path)`
  compares text, such as a run's diff, with a file.
- `ops.AddDependency(path, requirement, key="project.dependencies")` adds a Python package
  to a list of requirements in a TOML file, unless the list has any requirement for that
  package already, whatever its version or extras. If there's no
  `[project]` table to add to, or the project's dependencies are `dynamic`, it's left out
  with a warning and the rest of the plan goes ahead. Edit backends can do the same by
  raising the new `NotApplicableError`.
- An example of a generator in a package of its own, `examples/joinwright-fastapi`: it adds
  a router and its test to a FastAPI app.
- Marked regions in any text file: `ops.ReplaceRegion(path, region_id, content)` sets the
  lines between `# BEGIN joinwright:<id>` and `# END joinwright:<id>`. Markers in any
  comment style are found; a missing region is added at the end of the file (or the
  start, with `position="start"`), in its comment syntax (`#`, `//`, `<!-- -->`, ...,
  or `comment=` for other file types); markers someone placed are filled. Other content
  in the region is a conflict unless `replace=True`. Regions are recorded in the
  manifest, so a re-run updates its content and stops on a hand edit. A region can't
  break a Python, TOML or YAML file that parsed, and works in templates that don't (Helm,
  cookiecutter).
- Edits to TOML files, keeping comments, key order and layout (tomlkit, now a
  dependency). `ops.SetKey(path, key, value)` sets a key such as
  `"tool.ruff.line-length"` (or `("tool", "setuptools.packages")` for keys with dots),
  creating the tables on the way; a different value already there is a conflict unless
  `replace=True`. `ops.AppendToArray(path, key, value)` appends to an array unless an
  equal value is there. Values are data: strings, numbers, booleans, lists and dicts.
  Both are recorded in the manifest, so a re-run updates a value it set and stops on one
  changed by hand. Every edit is checked by parsing the result.
- The same config ops edit JSON and YAML files. Only the lines an edit changes are
  written: JSON keeps every other byte (arrays on one line, escapes, indentation) and new
  items follow the layout around them; YAML (`.yaml`, `.yml`) keeps comments, quotes and
  indentation, and custom tags such as `!Ref`. A YAML edit that can't be written without
  re-indenting other lines, or that would change a value shared through an anchor
  (`&base`, `<<: *base`), is a conflict to resolve by hand. YAML needs the new `yaml` extra (`pip install 'joinwright[yaml]'`, which
  installs ruamel.yaml); without it, editing a YAML file is an error that says so, before
  anything is written. JSON with comments (JSONC) and YAML files with several documents
  can't be edited yet.
- A manifest, `.joinwright/manifest.toml`, to commit with your code. `joinwright run`
  records every file it generates, with a hash of the text and the run that wrote it (the
  generator and its options, without options at their default; options are committed,
  so they mustn't be secrets). A re-run updates a generated file nobody changed, stops
  with exit code `3` (`HandEditError`) before overwriting one changed by hand, listing
  every hand edit and conflict, and skips one deleted by hand with a warning, once. When
  a Python file was only reformatted, the error says so and suggests
  `[tool.joinwright.format]`. New `run` flags: `--overwrite` (replace hand edits and
  conflicting files), `--keep` (leave hand edits, write the rest) and `--restore`
  (recreate deleted files). It also warns, once, about files a run no longer generates.
  An invalid or newer manifest is a `ManifestError` and is never overwritten. From
  Python: `run(..., on_hand_edit="stop" | "keep" | "overwrite", restore=False)`,
  `execute(..., generator=, options=)`, and `Result.kept`, `skipped`,
  `manifest_updated` and `recorded`.
- `joinwright status [--project PATH]`: a table of every recorded file and edit, with
  the generator, what it is and its state (`ok`, `changed by hand`, `removed by hand`,
  `deleted`, `can't be read`, ...), and a summary line. It exits `0` and runs no project code.
- The manifest records edits to existing files too (`AddImport`, `InsertInto`,
  `AppendToList`, and ops from packages that are dataclasses), with the code and the
  anchor as data. A re-run updates a function or class it inserted if nobody changed it
  (stopping with exit `3` if someone did, unless `--keep` or `--overwrite`), skips an
  edit removed by hand with one warning (`--restore` puts it back), and warns once about
  edits it no longer makes. An edit already in the file is recorded rather than added
  again. `ops.InsertInto(..., replace=True)` replaces an existing definition of the same
  name. Edit backends may define `identity(op)`.
- Edits to existing Python files, with comments and formatting preserved (libcst).
  `ops.AddImport(path, module, names)` adds `import module` or
  `from module import names` (aliases written `"numpy as np"`), unless a module-level
  import already binds the same name; missing names join an existing from-import in its
  own style. A new `from __future__` import goes first. Files a plan edits
  must parse (by libcst's grammar) before anything runs (the error gives the line
  and column) and after each edit. With a formatter configured, edited files are formatted
  only if they were already formatted; otherwise the result warns and leaves the edits
  unformatted. The CLI reports `modified` files.
- Anchors and two more edits (`joinwright.anchors`): `ops.InsertInto(path, anchor, code,
  position="end")` inserts statements at the start or end of a module, class or function
  body, or before or after a class, function, variable or `Statement(code)`;
  `ops.AppendToList(path, Variable(name), value)` appends to a list or tuple literal, also
  an empty one spread over lines (`ROUTERS = [`, a comment, `]`). Both
  are no-ops when the code or value is already there (compared by meaning, not text) and
  keep the file's layout and comments. A different definition of an existing name is a
  conflict. Missing anchors suggest close names; ambiguous ones give line numbers. Anchors
  are shared across languages and interpreted by each edit backend.
- `FileChange.newline` (`"\n"` or `"\r\n"`): the line ending a file is written with.
  Diffs use it, so the diff of a `\r\n` file applies with `git apply`.
- Edit backends: `joinwright.backends.EditBackend` and the `joinwright.backends` entry
  point group, for packages that add file types or operations.
- Command line: `joinwright list` (a table of generators and where they come from),
  `joinwright show <generator>` (description, source and options) and
  `joinwright run <generator>`, which writes by default; `--dry-run` prints the diff
  instead. A generator's options are its flags, e.g. `--holder "Ada Lovelace"`. Results go
  to stdout and messages to stderr; exit codes are `0` success, `1` error, `2` usage error
  (including an unknown generator), `3` a conflict blocked the run. Errors have no
  traceback unless `--debug`, and may suggest a next step. Color only on a terminal and
  without `NO_COLOR`.
- Optional formatting of written files with the project's own commands, configured in
  `[tool.joinwright.format]` in `pyproject.toml`; off unless configured, and `--no-format`
  skips it for one run. `--no-local` runs none of the project's own code: neither its
  project-local generators nor its formatter commands (generators from installed packages
  still load). Formatter commands time out after
  60 seconds. `joinwright.run(..., formatting=False)` and
  `execute(..., formatter=...)` in Python.
- Errors can carry a `hint` for CLI users; `GeneratorFailedError.location` says where a
  generator's own code failed.
- Built-in `license` generator: writes an MIT LICENSE (with `holder` and `year`) or the
  verbatim Apache-2.0 text.
- Generators: `@generator(name, options=..., description=...)` turns a function
  `(opts, ctx) -> Plan` into a named `Generator`. Options are a dataclass, checked when the
  decorator runs. `ctx` is a read-only `Context` (`read`, `exists`, `glob`). Templates are
  found in a `templates/` directory next to the generator's module.
- `joinwright.run(name, project=..., options=..., dry_run=...)` finds a generator by name and
  runs it. Generators are discovered from joinwright's built-ins, installed packages (the
  `joinwright.generators` entry point group) and `.joinwright/generators/*.py` in the
  project, which can replace generators of the same name, with a warning in
  `Result.warnings`.
- Core library API: build a `Plan` of operations and apply it with
  `execute(plan, project, dry_run=...)`, which returns a `Result` with the changes and a
  unified diff. Nothing is written in a dry run, or when any operation fails.
- `ops.CreateFile(path, content)` and `ops.Render(template, path, **context)`. Re-running a
  plan is a no-op; creating a file over different content is a `ConflictError`.
- `Templates.from_directory()` and `Templates.from_package()` for Jinja2 templates, with
  strict undefined variables and helpful "did you mean" errors.
- Plan paths are validated: relative, forward slashes, and never outside the project, even
  through symlinks. A file reached through an in-project symlink is the same file as its
  target.
- Files are read and written as UTF-8, keeping each file's line-ending style and
  permissions. Writes go through temporary files and renames.
- Exception hierarchy rooted at `joinwright.JoinwrightError`.
- `jinja2` is now a dependency.
- `joinwright` command. For now it only prints the version and usage, and supports
  `--version`.
- `joinwright.__version__`, read from the installed package metadata.

### Removed

- The `hello()` placeholder function.

## 0.0.1 - 2026-12-07

### Added

- Initial placeholder release.
