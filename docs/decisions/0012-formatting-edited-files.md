# 0012: Edited files are formatted only if they were formatted before

- **Status:** Accepted (maintainer decision in PR #9)
- **Date:** 2026-12-08
- **Phase:** 3

## Context

[ADR-0011](0011-formatting.md) formats each created file before it's compared with the
file on disk, so re-runs compare formatted text with formatted text. Phase 3 adds edits to
existing files, and those files were written by people. Running the project's formatter
over a whole edited file would also reformat every line the plan didn't touch, if the file
wasn't formatted to begin with. That gives a noisy diff, and a change the user didn't ask
for.

## Decision

- Files created by `CreateFile` and `Render` are formatted as before (ADR-0011).
- A file changed by edit operations is formatted **once, after all operations**, and only
  if formatting it as it was on disk changes nothing, i.e. it was already formatted. Then
  formatting the edited file can only change the lines the plan touched.
- Otherwise the edits are written unformatted, and the result has a warning:
  "left the changes to app/main.py unformatted: it isn't formatted the way
  [tool.joinwright.format] says, so formatting it would also change lines the plan didn't
  touch." The CLI prints it like other warnings.
- A file that's created and then edited in the same plan is formatted, since none of it is
  the user's.

Re-runs stay idempotent because edit operations recognize their own changes by meaning,
not by text: `AddImport` finds `from app.routes import invoices` however the formatter
laid it out ([ADR-0013](0013-add-import-rules.md)). A re-run then changes nothing, and
nothing is formatted.

## Alternatives considered

- **Always format edited files.** Simple, but reformats code the plan didn't touch in any
  project that isn't fully formatted, which is exactly what ADR-0011 avoided by not
  auto-detecting formatters.
- **Never format edited files.** Inserted code would ignore the project's style even in a
  formatted project, and each generator would have to match it by hand.
- **Format only the inserted lines.** Formatters work on whole files (ruff, black,
  prettier), so this would mean formatting a fragment out of context, which changes how
  it's indented and wrapped.

## Consequences

- One extra formatter call per edited file (on its original text), only when a formatter
  is configured and the plan changes the file.
- A project whose files aren't formatted gets unformatted (but valid) edits and a warning
  that says why. Formatting the project once makes the warning go away.
- Edit operations must stay idempotent on formatted output. The Hypothesis tests check
  idempotency on varied layouts; the formatting tests check a formatted re-run.
