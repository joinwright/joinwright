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
