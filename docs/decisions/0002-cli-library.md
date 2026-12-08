# 0002: CLI library

- **Status:** Accepted (maintainer decision in PR #5)
- **Date:** 2026-12-07
- **Phase:** 2

## Context

joinwright needs a CLI with subcommands (`list`, `show`, `run`, `status`, ...). The options
for `run` are **dynamic**: each generator declares its own options as a dataclass, so the
CLI must build options at runtime from type hints. Per [0001](0001-library-with-cli.md),
the CLI library is a runtime dependency of the whole package, so it should be small.

## Decision

Use **Click**. Map generator option dataclasses to Click parameters ourselves in
`joinwright.options` (see [0007](0007-options-to-cli-flags.md)).

Click also exits with code `2` on usage errors, which is the code
[design §11](../design.md#11-cli) reserves for them.

## Alternatives considered

- **Typer** — pleasant for static commands, but builds commands from function signatures,
  which fights dynamic per-generator options. Also pulls in Rich and Shellingham, which
  is a heavier dependency for library users.
- **Cyclopts** — modern and type-hint driven, but younger, and the dynamic-options case is
  less established.
- **argparse (stdlib)** — no dependency, but subcommands, colored help and testing are all
  more work, and there's no equivalent of Click's `CliRunner` for tests.

## Consequences

- One small, stable dependency with a mature testing helper (`click.testing.CliRunner`).
- The dataclass → option mapping is ours to write and test, which also keeps it independent
  of the CLI library if this decision is ever revisited.
