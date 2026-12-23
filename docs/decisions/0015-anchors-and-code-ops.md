# 0015: Anchors and code operations are shared across backends

- **Status:** Accepted (maintainer decision in PR #10); the conflict rule for an existing definition narrowed by
  [ADR-0017](0017-regeneration-rules.md)
- **Date:** 2026-12-09
- **Phase:** 3

## Context

Phase 3 adds `InsertInto` and `AppendToList`, which edit code at an *anchor*: a place in
a file such as a class or a statement. Design §4 put `anchors.py` at the top level, which
reads as shared, but the ops in `ops/python.py`, which reads as Python-only. Phase 8 adds
TypeScript, so where these live decides whether generator authors learn one vocabulary or
one per language.

The plan also listed `AfterStatement(code)` and `BeforeStatement(code)` as anchors, next
to `InsertInto`'s `position`.

## Decision

**Shared, interpreted by each backend** (maintainer's choice before implementation):

- `joinwright.anchors` has `Module()`, `Class(name)`, `Function(name)`, `Variable(name)`
  and `Statement(code)`, as frozen dataclasses. `Class`, `Function`, `Variable` and
  `Statement` take `within=` a `Class` or `Function`; `Class("A").function("b")`,
  `.variable(...)` and `.nested_class(...)` are shortcuts.
- `ops.InsertInto(path, anchor, code, position="end")` and
  `ops.AppendToList(path, anchor, value)` live in `ops/code.py` and go to the backend for
  the file's extension, like every edit. `code` and `value` are in that file's language.
- Each backend documents what each anchor means for its language, and its `supports()`
  returns false for anchors it doesn't know, so the op is unsupported there. `AddImport`
  stays Python-only: import syntax differs too much between languages.
  *(Changed in Phase 8 by [ADR-0026](0026-typescript-edits-with-tree-sitter.md): it works on
  TypeScript too.)*

**One `Statement` anchor plus a position**, instead of `AfterStatement`/`BeforeStatement`
(maintainer agreed): `InsertInto(path, Statement("app = FastAPI()"), code,
position="after")`. Positions are `"start"`/`"end"` of the body of a `Module`, `Class` or
`Function`, and `"before"`/`"after"` any anchor but `Module`. Invalid combinations are a
`PlanError` when the op is created.

**What anchors mean in Python:**

- Definitions are found **directly** in the module or `within` body, not inside `if` or
  `try` blocks there. `Function` includes `async def` and decorated functions; `Variable`
  is an assignment or annotated assignment, also one target of several (`a = X = ...`).
- `Statement(code)` matches by syntax tree (the `ast` module's dump), so layout,
  comments and quote style don't matter. One statement of a line with several matches and
  stands for that line.
- `"start"` is after the docstring, and for a module also after the imports at the top.
  A body that is only `pass` or `...` is replaced (stub and Protocol classes use `...`).
- Missing anchors are an `AnchorNotFoundError` that suggests a close name ("did you mean
  'Settings'?"), says if the name is another kind ("'Settings' is a class there"), or
  lists what's there. Several matches are an `AmbiguousAnchorError` with their line
  numbers (two `def x` for a property and its setter, for example).

**When it's already there:**

- `InsertInto`: the same statements, by syntax tree, appear in a row anywhere in the
  target body. Code that is only **partly** there is inserted again in full: inserting
  `import x` and `foo()` into a body that has `foo()` adds both, so `foo()` is then there
  twice. Generators that insert several independent statements should use one op each. If the code defines a function or class whose name the body already
  defines differently, that's a `ConflictError` instead of a second definition. Without
  it, editing an inserted function by hand would make the next run insert it again; the
  manifest (Phase 4) can later tell joinwright's own definitions from the user's.
- `AppendToList`: an element equal by syntax tree (`'a'` equals `"a"`). Starred elements
  (`*rest`) aren't values. The variable must be assigned a list or tuple literal;
  anything else (`list(...)`, `[1] + rest`) is an `AnchorError`.

**Layout:** inserted code is re-indented for where it goes; definitions get two blank
lines around them in a module and one in a class or function. Code inserted after
something, or at the end, sits directly below it; code inserted before something, or at
the start, sits directly above it, taking over the blank lines above. Lists keep their
layout: one line, or one element per line with or without a trailing comma, comments
staying with their elements; one-element tuples stay tuples. In an empty list or tuple
whose brackets are on separate lines (`ROUTERS = [` … `]`, often with a placeholder
comment), the value goes on its own line, indented like the comment (or four spaces), with
a trailing comma, and the closing bracket stays on its own line.

## Alternatives considered

- **Python-specific anchors and ops** (`anchors.python`, `ops.python.InsertInto`). Exact
  meanings, but a near-identical vocabulary per language. Splitting later (if Phase 8
  shows the meanings don't carry over) breaks less than merging later.
- **`AfterStatement`/`BeforeStatement` anchors.** They allow nonsense such as
  `InsertInto(AfterStatement(x), position="start")`, and need one anchor per direction.
- **Search definitions anywhere** (inside `if`, `try`, nested bodies). Finds more, but
  an anchor could match code that doesn't always run, and ambiguity grows.
- **Insert a second definition, or skip silently, when the name exists.** The first
  breaks the file's meaning (the later definition wins); the second hides that the
  generator's code isn't there.

## Consequences

- Phase 8 tests whether `Class`, `Function` and `Variable` carry over to TypeScript (e.g.
  whether `export const f = () => ...` is a `Function`). If they don't, split them then.
  *(They do: [ADR-0027](0027-what-the-shared-ops-and-anchors-mean-in-typescript.md).)*
- Re-runs stay no-ops after a formatter, since matching is by syntax tree (ADR-0012).
- Statement matching renders and parses statements to compare them, which is fine for
  source files; it takes time proportional to the body length times the code length.
