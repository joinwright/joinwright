# 0010: CLI behavior and output

- **Status:** Accepted (maintainer decision in PR #5, D8 and Q1–Q6)
- **Date:** 2026-12-07
- **Phase:** 2

## Context

The CLI is the first thing most users see. Its output, defaults and exit codes are hard
to change once scripts depend on them. They were agreed from hand-written sessions
(`docs/proposals/phase-2-cli-mockups.md`, reviewed in PR #5) before implementation. Since
Phase 2 (4/4), [`docs/showcase.md`](../showcase.md) shows the real sessions, generated from
runs, and the mockups are deleted.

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

## Implementation notes (Phase 2 (3/4))

- **Files of a real run on stdout.** `created  LICENSE` lines are the run's result, so they
  go to stdout; the blank line and `Created 1 file.` go to stderr, like the dry-run
  summary.
- **`list` and `show` take `--project` and `--no-local`** too, since the generators they
  see depend on the project (ADR-0008).
- **`--debug` belongs to `run`.** The "(Run with --debug …)" line is only printed for exit
  `1` errors from a command that has the flag. With `--debug`, the traceback is printed,
  followed by the usual `Error:` line and hint.
- **`run` is a Click group whose commands are the generators.** `run`'s own flags are read
  from the arguments before Click parses them, because discovery needs `--project` and
  `--no-local` to build the generator's command; Click then parses and checks them as
  usual. `joinwright run --help` lists the generators; `joinwright run` alone prints the
  same help and exits `2` (a missing argument).
- **Colors.** Click doesn't know `NO_COLOR`, so joinwright checks it. `Error:` isn't
  colored, matching Click's own usage errors. Diff lines are colored by position in each
  hunk (from the `@@` line counts), so a removed line `-- x`, shown as `--- x`, isn't
  taken for a file header.
- Error messages are printed with a capital first letter; usage errors from an options
  class also get a final period, like Click's own.
