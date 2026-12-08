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
- `--no-local` skips project-local generators for one command.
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

- Users must treat `joinwright` in an unfamiliar repository like `pytest` or `make`:
  read the generators first, or use `--no-local`.
- This is security-relevant; revisit if the threat model changes.
