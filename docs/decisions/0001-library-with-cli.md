# 0001: Package joinwright as a library with a CLI entry point

- **Status:** Accepted
- **Date:** 2026-12-07
- **Phase:** 0

## Context

The repository was created with `uv init --lib`: it has a build backend (`uv_build`), a
`src/joinwright/` layout and a `py.typed` marker. joinwright also needs a `joinwright`
command. The question is whether it should be a uv "library" or a uv "application".

joinwright's primary users are generator authors, who write `from joinwright import
generator, Plan, ops` in their own packages. Its secondary users run generators from the
command line.

## Decision

Keep the current library setup and add a console script:

```toml
[project.scripts]
joinwright = "joinwright.cli:main"
```

Confirmed in Phase 0 against uv 0.13.10 by generating each project type and comparing
them with this repository.

## Alternatives considered

- **An application without a build system** (`uv init --app --no-package`; in older uv
  versions this was the default for plain `uv init --app`) — creates a `main.py` and no
  `[build-system]`, so the project can't be installed as a dependency or published to PyPI.
  Generator packages couldn't depend on it. Rejected.
- **A packaged application** (`uv init --app --package`; in uv 0.13.10 also what plain
  `uv init --app` produces) — a build system, `src/` layout and a `[project.scripts]` entry.
  Apart from the missing `py.typed`, this is the current setup plus a script, so switching
  gains nothing.
- **Separate packages for library and CLI** (`joinwright` and `joinwright-cli`) — more to
  release and version for no clear benefit at this size. Can be revisited if the CLI's
  dependencies grow heavy.

## Consequences

- One distribution provides both `import joinwright` and the `joinwright` command.
- The CLI library becomes a runtime dependency for everyone, including authors who only use
  the API. Keep it lightweight (see [0002](0002-cli-library.md)). Until it is chosen in
  Phase 2, the placeholder CLI uses `argparse`, so joinwright has no runtime dependencies.
- `py.typed` stays, so type checkers use joinwright's annotations in generator packages.
