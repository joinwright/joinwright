# Changelog

All notable changes to joinwright are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project aims to follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html) (0.x releases may change the API).

## Unreleased

### Added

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
