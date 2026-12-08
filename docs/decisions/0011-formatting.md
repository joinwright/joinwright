# 0011: Formatting is off unless configured

- **Status:** Accepted (maintainer decision in PR #5, D9)
- **Date:** 2026-12-07
- **Phase:** 2

## Context

Generated code should match a project's formatter. Design §15 asked whether joinwright
should run a formatter by default when it detects one.

## Decision

Formatting is off unless the project configures it in `pyproject.toml`:

```toml
[tool.joinwright.format]
"*.py" = ["ruff", "format", "-"]
```

Each command reads a changed file on stdin and writes the formatted text to stdout. It runs
in pipeline step 7, before the diff, so dry runs show formatted output and re-runs stay
idempotent. `--no-format` turns it off for one run. Phase 2 provides the hook; the example
generator doesn't use it.

## Alternatives considered

- **Auto-detect** (e.g. run ruff when `[tool.ruff]` exists). Once existing files are edited
  (Phase 3), this would also reformat code the generator didn't touch, giving noisy diffs,
  and output would depend on the installed formatter version.
- **Leave formatting to each generator.** Every author would solve the same problem.

## Consequences

- Projects opt in once, with the exact command they already use.
- A failing formatter command is an error that names the file and the command.

## Implementation notes (Phase 2 (3/4))

- **When:** each file's new text is formatted as it's produced, before it's compared with
  the file on disk, not as a separate pass after all ops. Formatting after the comparison
  would make every re-run report a conflict (unformatted output vs. the formatted file).
  Phase 3's edits to existing files will need to revisit this. See design §7.
- **Matching:** patterns are matched against the project-relative path like
  `PurePath.match` (`"*.py"` matches `app/main.py`); the **first** matching pattern wins.
  `{path}` in an argument is replaced by the file's project-relative path (e.g.
  `["ruff", "format", "--stdin-filename", "{path}", "-"]`). Commands run in the project
  directory, with UTF-8 on stdin and stdout.
- **Errors:** a command that can't be started, exits non-zero (its stderr is included) or
  writes non-UTF-8 output raises `FormatError` with the hint "… or run with
  --no-format." Nothing is written. A malformed table or `pyproject.toml` is also a
  `FormatError`.
- **API:** `joinwright.run(..., formatting=True)` loads the project's configuration;
  `execute(..., formatter=...)` takes any `(path, text) -> text` function.
