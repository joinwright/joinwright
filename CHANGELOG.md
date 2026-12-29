# Changelog

All notable changes to joinwright are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project aims to follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). In 0.x, a minor
release may change the API, as
[ADR-0029](docs/decisions/0029-the-public-api-and-what-stays-stable-in-0-x.md) says.

## 0.3.0 - 2026-12-29

Cleaning up after generators, and checking them: `prune` removes what's no longer generated, a line that a generator
changes is replaced instead of added again, and CI can check that generated code is up to date.
Projects made with 0.1.0 and 0.2.0 work as they are. Once 0.3.0 has recorded something that was there before it,
0.2.0 can't read the manifest any more, so a team should upgrade together.

### Breaking

- An `AddImport` in a Python file that would change what a name means is a conflict (exit code 3): the file
  imports the name from somewhere else, or defines it. Before, the import was added, and the code
  that was there used the other one. `--overwrite` can't replace it. Not a conflict: `import xml.dom` next to
  `import xml.sax`, a name that's imported in `try` and again in `except ImportError`, and the same
  import under `if TYPE_CHECKING:`. A run also stops if an import of its own was changed by hand to another
  one of the same name; `--keep` leaves it.
  [ADR-0034](docs/decisions/0034-when-a-changed-statement-replaces-the-old-one.md) has the rules.
- A Python function or class whose new version needs a name that's defined below it, such as `def g(n=LIMIT):`, moves to
  below that, with a warning. So does a TypeScript `const`, `let`, `var`, class, enum or field, such as
  `const lim = make(OPTIONS)`. If it can't, for example because something in between calls it, it's a conflict (exit
  code 3), and the message says what to put where. Before, it stayed where it was, and the file failed when it ran. Names
  used only inside a function's body don't count.
  [ADR-0034](docs/decisions/0034-when-a-changed-statement-replaces-the-old-one.md#a-definition-that-now-needs-something-below-it)
  has the rules.
- Updating a Python function or class, or a TypeScript function, class, member, `const`, `let`, `var`, enum, interface
  or type, no longer drops the comments that someone added inside it. The run stops (exit code 3) and names them, as
  for any other change by hand. `--overwrite` drops them, and `--keep` leaves the definition as it is. The message
  says how to have both the comment and the update. The same goes for a region that someone put in a class. Comments
  right above the definition stay, as before, and `joinwright status` still says `ok`.
  [ADR-0037](docs/decisions/0037-comments-that-someone-added-to-a-definition.md) has the rules.

### Added

- `joinwright prune` removes what's no longer generated: files, settings, statements, imports and regions.
  It leaves what was changed by hand, what was there before joinwright, what the code still uses, and
  dependencies, and says why. `--dry-run` shows the diff, paths limit it to some files or folders, and
  `--keep PATH` makes a file yours. [ADR-0032](docs/decisions/0032-removing-whats-no-longer-generated.md) has the rules.
  What 0.1.0 and 0.2.0 recorded doesn't say what was there before, so look at `--dry-run` first in projects
  that used them.
- `joinwright forget --prune` removes what a recorded run made, or with `--all` every run of a generator. It
  works when the generator is no longer installed.
- `joinwright status --check` fails (exit code 3) if generated code was changed or removed by hand, or can't be
  checked, and `joinwright regenerate --check` (exit code 1) if the project isn't what its generators make now.
  Neither writes anything. The first is also a [pre-commit](https://pre-commit.com) hook, `joinwright-status`.
  [ADR-0035](docs/decisions/0035-checks-for-ci-and-pre-commit.md) has the rules.
- The authoring guide has a chapter on changing a generator: what replaces what, and what `prune` leaves.
- The manifest records what was there before joinwright
  ([ADR-0033](docs/decisions/0033-recording-what-was-there-before-joinwright.md)).
- Edit backends can have a `remove` and a `still_uses` method, which `prune` uses. Both are optional.
- Edit backends can have a `same_thing` and a `replace` method, to replace a statement that changed. Both are
  optional.
- Operations from installed packages are updated in place when the generator changes them, as a `SetKey` is, if their edit
  backend has `identity` and `replace`. Before, the run stopped, also with `--overwrite`, or both values were in the
  file. Other backends behave as before. The authoring guide has
  [an example](docs/authoring.md#operations-of-your-own), and
  [ADR-0038](docs/decisions/0038-updating-a-packages-operations-in-place.md) the rules.

### Changed

- If a generator changes a statement, import or requirement that it made before, the new one takes the place of
  the old one: `limiter = Limiter()` becomes `limiter = Limiter(100)`, `app.include_router(x)` gets a `prefix`,
  and `from a import x` becomes `from b import x`. Before, both were in the file. It has to be clear that both
  are about the same thing, and otherwise the new one is still added next to the old one, with a warning. So
  is one that uses a name that's defined below the old one.
- If a generator changes only the comments of a Python or TypeScript definition or single statement, they're written, unless someone
  changed the comments there. Before, nothing was, so a project never got a `# noqa` or `// @ts-expect-error` that a generator added, and `joinwright
  regenerate --check` passed. It now fails until someone runs `regenerate`.
- A generator's comment right above a Python or TypeScript definition is updated with it, if nobody changed it. A new one never goes
  between a comment such as `# pylint: disable-next=…` or `// eslint-disable-next-line` and the code.
- What a run no longer generates is one warning with a list, which names `joinwright prune`. What was there
  before joinwright isn't in it, and neither is what's still generated in another form, such as
  `from a import x` when the generator now adds `from a import x, y`.
- The manifest has `version = 2` if it records something that was there before. joinwright 0.2.0 and earlier
  don't read it, and say to upgrade.
- `joinwright status` says "skipped by runs" next to what was removed by hand if a run has noted that.
- When a generator is no longer installed, the error of `joinwright regenerate` names `forget --prune` too.

### Fixed

- A file that changes on disk while joinwright runs, for example because an editor saves it, is no longer
  overwritten. The run stops, and writes nothing. That includes the manifest, so two runs at once are nearly
  always noticed. [ADR-0036](docs/decisions/0036-files-that-change-during-a-run.md) has the details.
- An error message that starts with a path no longer has its first letter capitalized.
- An import of several names that's no longer generated stays recorded if only some of them were removed, so
  `prune` can remove the others.
- An edit that takes away the last use of a YAML anchor no longer removes the anchor.
- Code of several lines that ends in `"""` is recorded as it is. Before, the manifest had a backslash too many,
  so the next run said that the code was no longer generated, and recorded it twice. Such entries in Python
  and TypeScript code from 0.1.0 and 0.2.0 are now read as they were meant, and the next run that changes the
  manifest writes them right.
- When only the comment of a statement changed in the generator, the run no longer says that the statement isn't
  generated any more.
- `prune` no longer removes a comment that someone added to Python code if a generated one has the same text, and no longer
  leaves Python or TypeScript code because a formatter changed the spaces in a comment.
- A generated comment at the end of a TypeScript `const`'s line, or after a `}`, is updated. Before, each update added the
  new one next to the old one: `const g = 3; // third // second // first`. Comments that are doubled already stay.
- A generated comment above a TypeScript statement that has a U+2028 or form feed in it is updated and pruned with the
  statement. Before, it was left behind.

### Known limits

- If `SetKey` changes a list in a TOML or YAML file, comments that someone added inside the list are dropped.

## 0.2.0 - 2026-12-24

Running a generator again as a project changes: with other options, or after the generator improved.
Projects made with 0.1.0 work as they are, and the manifest's format is the same.

### Added

- `joinwright regenerate` repeats the recorded runs with the options they had, for example after
  upgrading a generator. `joinwright regenerate route --name users --size 2` changes one option and keeps
  the others. Everything is written at once, or nothing if a run fails, and the error lists every problem.
  [ADR-0031](docs/decisions/0031-repeating-the-recorded-runs.md) has the rules.
- `joinwright forget` drops a recorded run, or with `--all` every run of a generator, without changing
  its files. It works when the generator is no longer installed.
- `@generator(..., identity=...)` says which options make a separate setup: `("name",)` for one per
  name, `()` for one per project. A run with other options then updates what the earlier run of the
  same setup made, instead of conflicting with it. A value changed by hand still stops the run.
  A generator that declares it needs `joinwright>=0.2`.
  [ADR-0030](docs/decisions/0030-changing-the-options-of-an-earlier-run.md) has the rules.
- With `identity`, a run warns about options that the earlier run had and that it leaves out.
- `new-generator` writes `identity=("name",)`.

### Changed

- `--overwrite` warns when it replaces a value, region, function or file that another run set, and names
  that run. Before, it only did so for files, and not for those of another generator.
- When a generated file was changed by hand and another run edits it too, the error names that run.
- A value, region or function that two runs set no longer changes hands silently when one of them
  wants something else. For two setups of a generator with `identity`, it's updated with a warning.
  Otherwise it's a conflict (exit code 3), also between two generators, and `--overwrite` takes it over.
- A conflict with a value that an earlier run set names that run, and says what to do.
- A file, edit or value that's no longer generated, and that you removed, is forgotten. If a run
  generates it again, it's made again, not skipped as removed by hand.
- The warning about a file that's no longer generated says to remove it if you don't need it.

### Fixed

- After `--overwrite`, `status` no longer says "changed by hand" about what joinwright itself replaced.
- `status`, and a run's warnings about what it no longer generates, no longer end in a traceback for
  a TOML, JSON or YAML file that doesn't parse.

## 0.1.0 - 2026-12-23

The first release to use: 0.0.1 only reserved the name.

### Added

**Generators**

- `@generator` turns a function `(opts, ctx) -> Plan` into a generator. Its options are a dataclass,
  whose fields become command line flags. `ctx` reads the project's files.
- Generators come from the project's `.joinwright/generators/`, from installed packages (the
  `joinwright.generators` entry point group), or from joinwright: `license` writes an MIT or
  Apache-2.0 LICENSE.
- `joinwright new-generator NAME` creates a working generator, with a template and tests.
- [Writing a generator](docs/authoring.md) is the guide, and `examples/joinwright-fastapi` a complete
  package with a generator.

**Operations** (`joinwright.ops`)

- `CreateFile` and `Render` create a file, from text or from a Jinja2 template. `CreateOnce` creates
  one that people then edit, and never touches it again.
- `AddImport`, `InsertInto` and `AppendToList` edit Python and TypeScript files. *Anchors*
  (`joinwright.anchors`) say where: a module, class, function, variable or statement.
- `SetKey` and `AppendToArray` edit TOML, JSON and YAML files as data. `AddDependency` adds a Python
  package to a list of requirements in a TOML file.
- `ReplaceRegion` sets the lines between two marker comments in any text file.
- Edits keep the comments and formatting around them, and a file that parsed before an edit still
  parses after it. Making an edit that's already there changes nothing.
- YAML needs the `yaml` extra (`pip install 'joinwright[yaml]'`), and TypeScript the `typescript`
  extra.

**Running**

- `joinwright run NAME` runs a generator, and `--dry-run` shows the diff instead. All changes are made
  in memory first, so if one fails, nothing is written. `list`, `show` and `status` show the generators,
  their options, and what was generated.
- `.joinwright/manifest.toml`, to commit with your code, records what joinwright wrote. A later run
  updates that, and stops with exit code `3` at anything changed by hand, unless you pass `--keep` or
  `--overwrite`. What you deleted stays deleted, unless you pass `--restore`. The manifest records the
  generator's options too, so they mustn't be secrets.
- `[tool.joinwright.format]` in `pyproject.toml` formats what joinwright writes with your own commands,
  such as ruff.
- `--no-local` runs none of the project's own code: no generators from `.joinwright/`, and no
  formatters.

**For Python code and packages**

- `joinwright.run()` runs a generator, and `joinwright.execute()` a plan. Both return a `Result` with
  the changes and the diff. Every error is a `JoinwrightError`.
- `joinwright.testing` has `Project`, to run a generator in a temporary project, and
  `assert_snapshot`.
- Packages can add file types and operations with an `EditBackend` (`joinwright.backends`).
- [ADR-0029](docs/decisions/0029-the-public-api-and-what-stays-stable-in-0-x.md) says what's public, and what stays stable
  between releases.

### Known limits

- JSON with comments and YAML files with several documents can't be edited.
- A run warns about files and edits it no longer makes, but doesn't remove them.
- joinwright reads and writes only UTF-8 text files.

### Removed

- The `hello()` placeholder function.

## 0.0.1 - 2026-12-07

### Added

- Initial placeholder release.
