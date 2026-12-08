# 0010: CLI behavior and output

- **Status:** Accepted (maintainer decision in PR #5, D8 and Q1–Q6)
- **Date:** 2026-12-07
- **Phase:** 2

## Context

The CLI is the first thing most users see. Its output, defaults and exit codes are hard
to change once scripts depend on them. They were agreed from hand-written sessions
(`docs/proposals/phase-2-cli-mockups.md`) before implementation.

## Decision

- **`run` writes by default.** `--dry-run` prints the diff and writes nothing. A real run
  prints one line per changed file (`created` / `modified`) and a count, not the diff.
  Nothing to do: "Nothing to change; the project is already up to date."
- **stdout carries results** (the diff, the `list` table, `show` text); **stderr carries
  messages** (summaries, warnings, errors). `joinwright run … --dry-run > change.patch`
  gives a clean patch.
- **`list`** prints a table with a header (`NAME`, `DESCRIPTION`, `SOURCE`), sorted by name,
  in the style of `docker ps`. Descriptions are truncated to the terminal width.
- **`show NAME`** prints the description, the source and the options (as in
  `run NAME --help`). It doesn't list templates.
- **Exit codes** (design §11): `0` success or nothing to change, `1` error, `2` usage error,
  including an **unknown generator name** (with a "did you mean"), `3` conflicts or hand
  edits blocked the run.
- **Errors** print `Error: <message>` without a traceback. Errors may carry a **hint**: a
  short next step that names only actions a CLI user can take (e.g. "Move or delete
  LICENSE and run again."), printed on its own line. An unexpected exception from a
  generator's own code also shows the generator's file and line. `--debug` prints the
  full traceback.
- **Color** only on a terminal and when `NO_COLOR` isn't set: diff headers bold, `@@`
  cyan, `+` green, `-` red; `Warning:` yellow.

## Alternatives considered

- **Confirm before writing** ("Apply these changes? [y/N]", `--yes` to skip). Safer for
  first-time users, but every script and CI job needs `--yes`.
- **Dry run by default, `--write` to apply.** Unusual for generators; the project is
  normally under git, and joinwright refuses to overwrite content it doesn't own.
- **Everything on stdout.** Simpler, but the diff couldn't be piped cleanly.
- **Show the diff, or a per-file `+N -M`, after a real run.** Use `--dry-run` for details.
- **Unknown generator as exit `1`.** It's a typo on the command line; a specific code is
  more useful.

## Consequences

- `JoinwrightError` gets an optional `hint`. `ConflictError` from `CreateFile` drops the
  library wording "or change the path in the plan" in favor of a hint.
- The agreed sessions become CLI tests and the showcase (Phase 2 (3/4) and (4/4)).
