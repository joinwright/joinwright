# 0009: Project-local generators load without an opt-in

- **Status:** Accepted (maintainer decision in PR #5, D6)
- **Date:** 2026-12-07
- **Phase:** 2

## Context

Loading `.joinwright/generators/*.py` executes code from the repository joinwright runs
in. Design §15 asked whether that should need an opt-in. Running untrusted generators
safely is a non-goal (design §1).

## Decision

No opt-in. Running `joinwright` in a project loads its project-local generators, as
`pytest` loads a repository's `conftest.py` and `make` runs its Makefile. To keep this
visible:

- `joinwright list` and `show` print the file each generator comes from, and `run` warns
  when a project-local generator replaces another ([0008](0008-generator-discovery.md)).
- `--no-local` runs **none of the repository's code** for one command: it skips
  project-local generators and the formatter commands configured in the project's
  `[tool.joinwright.format]` ([0011](0011-formatting.md)), which would otherwise run on
  every `run`, even a dry run. (`--no-format` only turns formatting off, for a trusted
  project.) `joinwright.run(..., local=False)` does the same. It does **not** skip
  generators from installed packages (`joinwright.generators` entry points): those come
  from the user's environment, not the repository, so `--no-local` isn't "run nothing
  third-party".
- The docs say plainly that running joinwright in a repository runs that repository's
  generator code.

## Alternatives considered

- **Opt-in in the repository** (`[tool.joinwright] local-generators = true`). A hostile
  repository opts itself in, so this protects nothing and only adds a step.
- **Per-user trust, like `direnv allow`.** `joinwright trust` records the project and a
  hash of its generator files in the user's config directory; untrusted projects don't
  load local generators. Real protection for freshly cloned repositories, at the cost of
  a command, a config file outside the repository, and friction whenever a generator file
  changes. Can be added later if joinwright is used on untrusted code.

## Consequences

- Every new feature that runs code or commands taken from the repository must be skipped
  by `--no-local` too. Added in review of PR #7, after the formatter hook ran the
  project's commands even with `--no-local`.

- Users must treat `joinwright` in an unfamiliar repository like `pytest` or `make`:
  read the generators first, or use `--no-local`.
- This is security-relevant; revisit if the threat model changes.
