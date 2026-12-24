# 0018: `joinwright status` and the Python API for the manifest

- **Status:** Accepted (maintainer decisions in PR #12)
- **Date:** 2026-12-08
- **Phase:** 4
- **Extended by:** [ADR-0035](0035-checks-for-ci-and-pre-commit.md) (`--check`)

## Context

Users need to see what joinwright generated and what changed since, without running a
generator; Python callers need the same choices as the CLI's flags
([ADR-0017](0017-regeneration-rules.md)).

## Decision

### `joinwright status [--project PATH]`

- **One table**, one row per recorded file and edit: `PATH`, `GENERATOR`, `WHAT` and
  `STATE`. `WHAT` is `file` for a file and the recorded code for an edit (the value and
  variable for `AppendToList`, `"/invoices/"` in ROUTES), cut to the terminal's width
  with `…`. `STATE` is `ok`, `changed by hand` or `removed by hand` (for a file, `deleted`),
  read from the disk, not from the marks; a `stale` mark adds `, no longer generated`.
  Rows are sorted as in the manifest. A summary line counts what isn't `ok`.
- **Exit code `0`** whatever the state, like `git status`. A `--check` for CI and
  pre-commit can come with the pre-commit hook on the roadmap.
- **Streams as for `run`:** the table to stdout, the summary to stderr.
- **No project code runs**, so there's no `--no-local`: `status` reads the manifest and the
  files, and checks edits with the installed edit backends. It never imports a module
  because the manifest names it ([ADR-0016](0016-manifest-format.md)).
- **As built in Phase 4 (4/4):** a definition's `WHAT` is its backend's `identity`
  (`function 'health'`), as in the run's warnings (#14's review). Two more states cover
  records `status` can't judge: `unknown kind` (an op or anchor from a package that isn't
  installed, or a file type no backend handles) and `can't be checked` (applying the
  recorded op fails, e.g. invalid recorded code); `doesn't parse` is a file with a syntax
  error; `can't be read` is a file that isn't UTF-8, a directory where the file was, or
  a symbolic link to outside the project
  (so `status` still exits `0`; only a manifest it can't read is exit `1`). When
  everything is `ok`, the summary says "All N recorded files and edits are as joinwright
  left them."; an empty manifest says "Nothing is recorded in
  .joinwright/manifest.toml." `WHAT` is cut no shorter than 24 characters: in a narrow
  terminal, lines run past the width instead (#15's review).
- No manifest: "No .joinwright/manifest.toml; joinwright hasn't recorded anything in this
  project yet." (exit `0`).

### Python API

- `joinwright.run(..., on_hand_edit="stop", restore=False)`, with `on_hand_edit` one of
  `"stop"`, `"keep"` and `"overwrite"`; in Python one parameter is easier than two
  exclusive booleans. The CLI maps `--keep` and `--overwrite` to it.
- `Result` gains `kept` and `skipped`: what the run didn't write, and why (`Kept(path,
  what, reason="changed by hand")`, `Skipped(path, what, reason="removed by hand")`), and a
  `manifest_updated` flag for the summary. Warnings stay in `Result.warnings`.
- `execute(plan, project, ...)` doesn't use the manifest: it's the low-level call for plans
  built by hand and has no run to record. `execute(..., generator="route",
  options={"name": "invoices"})` turns it on, recording `options` as given (`None` values
  left out); `run()` passes the generator's options with defaults left out.

## Alternatives considered

- **`status` exits non-zero when something changed.** Useful in CI, but surprising for a
  command that reports; `--check` will do it.
- **Always use the manifest in `execute()`**, recording `generator = ""` for plans built by
  hand: records nobody can attribute, for little gain.

## Consequences

- `status` needs the edit backends to tell whether an edit is still there, so it builds
  each recorded op and asks its backend, without writing.
- Phase 4 (2/3) adds the `run()` parameters and `Result` fields for files; (3/3) adds
  `status` and edits.
