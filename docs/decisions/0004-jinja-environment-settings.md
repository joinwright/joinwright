# 0004: Jinja2 environment settings for templates

- **Status:** Accepted (maintainer review of PR #4)
- **Date:** 2026-12-07
- **Phase:** 1

## Context

Every generator's templates are rendered with the same Jinja2 environment. Its settings
change what every template outputs, so they are hard to change once generators exist. The
plan requires `StrictUndefined` and `keep_trailing_newline=True`. The whitespace settings
(`trim_blocks`, `lstrip_blocks`) and autoescaping still had to be chosen.

## Decision

Templates are rendered with:

| Setting | Value | Why |
|---|---|---|
| `undefined` | `StrictUndefined` | A missing variable is a generator bug, not an empty string. |
| `keep_trailing_newline` | `True` | Generated files end with a newline when the template does. |
| `trim_blocks` | `True` | A block tag on its own line doesn't leave a blank line. |
| `lstrip_blocks` | `True` | Indentation before a block tag isn't copied into the output. |
| `autoescape` | `False` | Templates produce source code, not HTML. |

With `trim_blocks` and `lstrip_blocks`, a template can indent its `{% for %}` and `{% if %}`
tags to match the code around them, and the output has no stray blank lines or spaces.
That matters for code, where whitespace is visible in diffs and, in Python, meaningful.

## Alternatives considered

- **Jinja2 defaults (`trim_blocks` and `lstrip_blocks` off).** Familiar to anyone who knows
  Jinja2, and the choice of Cookiecutter and Copier. But templates then need `{%-` / `-%}`
  everywhere to get clean code, which is easy to get wrong.
- **Make the settings configurable per `Templates`.** Possible later as an opt-out if a real
  need shows up. One default keeps templates portable between generators.

## Consequences

- Template authors coming from Cookiecutter/Copier need to know about the difference;
  the authoring guide (Phase 7) must say so.
- Explicit `{%-` / `-%}` still work, and are rarely needed.
