# 0008: Generator discovery, name clashes and broken plugins

- **Status:** Accepted (maintainer decision in PR #5, D3, D5, D7 and Q7)
- **Date:** 2026-12-07
- **Phase:** 2

## Context

Generators come from three places, and names can clash. Installed packages can fail to
import. Warnings should help without drowning out the output.

## Decision

**Sources, in order** (a later source wins a name clash):

1. **Built-ins** shipped with joinwright: a list in the package.
2. **Installed packages**: each entry in the `joinwright.generators` entry point group
   points at one `Generator` object, e.g. `license = "my_pkg.generators:license_file"`.
   The entry point name is the generator name; if the object's name differs, that entry is
   skipped with a warning.
3. **Project-local**: every top-level `Generator` in `<project>/.joinwright/generators/*.py`,
   loaded without an opt-in ([0009](0009-project-local-generators-without-opt-in.md)).

**Project root:** the current directory, or `--project PATH` (and `project=` in
`joinwright.run`). joinwright doesn't search parent directories.

**Name clashes:** the later source wins, and a warning names the winner and what it
replaces. Two generators with the same name **within one source** are an error.
`joinwright list` shows each generator's source.

**Broken plugins:** an installed package whose generator fails to import is skipped with a
warning naming the package and the error. `run` and `show` for that name fail with the
import error.

**Which warnings each command shows:**

- `list` warns about every clash and every broken package.
- `show NAME` and `run NAME` warn only about NAME: its clashes, and broken packages that
  provide NAME. Because entry point names are generator names, they import only the
  packages that provide NAME.
- `run` says which generator it actually used: "running 'license' from
  .joinwright/generators/license.py, which replaces the built-in one."
- A project-local file that fails to import is always reported (its names are only known
  after importing it). If the requested name isn't found, the error says that file may
  define it.

## Alternatives considered

- **Any clash is an error.** Then a project can't deliberately replace an installed
  generator.
- **Any import failure is an error for every command.** One broken package would break
  every command.
- **Clash warnings only in `list`/`show`.** A run could then silently use a replacement.
- **Clash warnings for every name on every command.** Too noisy once overrides are
  deliberate.
- **Walk up to find the project root** (like git). Convenient in subdirectories, but
  surprising in monorepos with several `pyproject.toml` files.

## Consequences

- Entry point names are part of a plugin's contract: they must match the generator names.
- `run` and `show` stay fast with many plugins installed, since they import only what they
  need.

## Implementation notes (Phase 2 (2/4))

- **Same name twice in one source** makes that name unusable: `list` warns ("skipping
  generator 'x': it is defined twice, in A and B"), and `run`/`show` of that name fail with
  `GeneratorLoadError`. Other generators keep working.
- **Project-local files:** only generators **defined in** a file count, not ones it imports
  from elsewhere, so re-exporting a built-in doesn't create a clash. Files are compiled and
  executed directly, so no `__pycache__` is written into the project. A file that hasn't
  changed since it was last executed in the process is reused, so its classes keep their
  identity (an options instance from one discovery is accepted by the next). The directory
  isn't added to `sys.path`, so generator files can't import helper modules next to them
  yet (see the roadmap).
- **Broken packages** are reported per generator name ("skipping generator 'yaml-config'
  from joinwright-broken 0.1.0: …"), which is what scoping by name needs. An entry point
  that points at something other than a `Generator` is reported the same way.
- `Result.warnings` carries the run-time clash warning for `joinwright.run()`.
