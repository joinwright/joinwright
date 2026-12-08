# 0014: Edit backends and their registry

- **Status:** Accepted (maintainer decision in PR #9)
- **Date:** 2026-12-08
- **Phase:** 3

## Context

Design §8 sketched an `EditBackend` protocol chosen by file extension, with plugins
registered through the `joinwright.backends` entry point group. Implementing it settled
some details that plugin authors depend on: the exact protocol, which backend wins when
several handle an extension, when files are checked, and what errors look like.

## Decision

**Protocol** (`joinwright.backends.EditBackend`):

```python
class EditBackend(Protocol):
    @property
    def name(self) -> str: ...  # "python"

    @property
    def extensions(self) -> tuple[str, ...]: ...  # (".py", ".pyi")

    def supports(self, op: Operation) -> bool: ...
    def apply(self, source: str, op: Operation) -> str: ...
    def validate(self, source: str, path: str) -> None: ...  # raises ParseError
```

- `name` and `extensions` are read-only properties, so plain class attributes satisfy the
  protocol under mypy.
- `validate` takes the path, so its `ParseError` can name the file. Design §8 had
  `validate(source)`.
- Backends get and return text with `\n` line endings. They don't read or write files.

**Registry.** For an operation, the backends whose `extensions` include the file's
extension are asked in order, **built-ins first**, then installed packages; the first
whose `supports(op)` is true applies it. A package can add backends for new file types,
or new operations for `.py` files, but can't take over operations a built-in backend
supports. Entry points name a backend object or a class called without arguments, and are
loaded only when no built-in backend supports an operation. `CreateFile` and `Render` stay
in the engine.

**When files are checked.** Before any operation runs, the engine finds the backend for
every edit in the plan and validates each file they edit that exists on disk. An
unsupported operation or a file with a syntax error fails the plan before anything is
applied. After each edit, the result is validated again; a failure there is reported as a
bug in the backend.

**Errors.**

- `ParseError`: the file doesn't parse. For Python, the line, column and message come
  from Python's own parser, which reports them more precisely than libcst, with the hint "Fix
  the syntax error in PATH and run again." Valid Python that libcst can't parse gets its
  own message.
- `UnsupportedOperationError`: no backend supports the op. The message lists the backends
  tried, or the extensions backends handle.
- `BackendError` (new): a backend package fails to load or doesn't provide a backend.
- Editing a file that doesn't exist is a `PlanError` with the hint "Check the path, or
  create PATH first."

**What "parses" means.** For Python, a file is checked against libcst's grammar, not the
running interpreter's: on Python 3.13, `except A, B:` and t-strings (3.14 syntax) pass the
check and can be edited. That's deliberate, since a project may target a newer Python
than the one running joinwright. It also means the check catches syntax errors, not
everything the compiler rejects (e.g. a misplaced `from __future__` import), so edit ops
must not produce such code themselves. *(Added in review of PR #9.)*

**libcst** is imported only when a plan contains an edit, not by `import joinwright` or
`joinwright list`; it roughly doubles start-up time.

## Alternatives considered

- **Installed backends first**, so a package could replace the built-in Python backend.
  That lets an installed package silently change how every generator's edits behave; a
  generator that needs different behavior can define its own op type instead.
- **Validate lazily**, when an op first reads a file. Then a plan could apply half its
  ops before finding the syntax error; checking up front gives the error before any work
  and matches "syntax errors in the input file produce a clear error before any op runs".

## Consequences

- Plugin backends can be tested like the built-in one, with text in and text out.
- Each edited file is parsed at least twice per op (apply, then validate). Fine for
  source files; worth revisiting if large generated files become common.
