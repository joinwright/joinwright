# 0007: Generator options as CLI flags

- **Status:** Accepted (maintainer decision in PR #5, D4)
- **Date:** 2026-12-07
- **Phase:** 2

## Context

Each generator declares its options as a dataclass ([0006](0006-generator-api.md)). The
CLI builds flags for them at runtime. The mapping should be predictable, so a generator
author knows the command line their options produce.

## Decision

| Topic | Rule |
|---|---|
| Required fields (no default) | `--flag`, marked required. No positional arguments. |
| Naming | `snake_case` field → `--kebab-case` flag. |
| `str`, `int`, `float`, `Path` | One value of that type. |
| `bool` | `--x/--no-x`; the default comes from the dataclass. |
| `Enum` | Choices are the enum **values** (`--kind apache-2.0`). |
| `list[str]` | The flag is repeated (`--tag a --tag b`). |
| `T \| None = None` | Optional, for any of the types above. |
| Help text | `field(metadata={"help": "…"})`. |
| Invalid values | A `ValueError` from the dataclass's `__post_init__` is a usage error, exit `2`. |
| Unsupported type | Error when the decorator runs, naming the field and its type. |
| Reserved names | Fields can't use the names of `run`'s own flags (`dry_run`, `project`, `debug`, …); checked when the decorator runs. |

## Alternatives considered

- **Required fields as positional arguments** (`joinwright run fastapi-router invoices`).
  Shorter, but order-dependent and different from optional fields.
- **Enum names instead of values.** Values are what users see in the output and docs.
- **Comma-separated lists.** Breaks on values that contain commas.
- **Help from attribute docstrings.** Needs source parsing; metadata is explicit.
- **Checking types only when a generator runs.** Errors would reach users instead of the
  author.

## Consequences

- The mapping lives in `joinwright.options`, independent of Click apart from the final
  step, so [0002](0002-cli-library.md) could be revisited.
- Adding a type later is backwards compatible; removing one isn't.

## Implementation notes (Phase 2 (3/4))

- `joinwright.options` describes each field (`OptionSpec`) without Click; `joinwright.cli`
  turns specs into Click options. `str`, `int`, `float` and `Path` use Click's types, an
  `Enum` is a `Choice` of its values, `list[str]` is a repeatable flag, and `bool` is
  `--x/--no-x`. Fields without a default are `required`.
- Defaults are shown in `--help` (`[default: mit]`), but a flag that isn't given is left
  out of the values passed to the options class, so the dataclass's own defaults and
  `default_factory` apply, exactly as with `joinwright.run()`.
- A `ValueError` from `__post_init__` is shown as a Click usage error (usage lines, then
  `Error: Invalid options for generator 'license': ….`, exit `2`).
