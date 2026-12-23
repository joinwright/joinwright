# 0026: TypeScript edits with tree-sitter

- **Status:** Accepted (maintainer decision in PR #25)
- **Date:** 2026-12-23
- **Phase:** 8

## Context

Phase 8 checks that ops and edit backends work beyond Python, with TypeScript as the second
language. That needs a parser that keeps every byte's position, and an answer to whether
`AddImport` can be shared. [ADR-0015](0015-anchors-and-code-ops.md) kept it Python-only,
because import syntax differs too much between languages; the plan's goal for this phase is
that the same `AddImport` works on `.py` and `.ts` files. This ADR covers parsing and imports.
Anchors, `InsertInto` and `AppendToList` are in
[ADR-0027](0027-what-the-shared-ops-and-anchors-mean-in-typescript.md).

## Decision

**tree-sitter parses, and joinwright splices.** An edit is a few insertions at byte offsets, so
everything else in the file stays as it was. The result is parsed again, like every edit. The
parts that aren't about TypeScript (positions, splices, adding to a comma-separated list) are in
`backends/_tree_sitter.py`, for other languages later.

- **An optional extra**, `joinwright[typescript]`: `tree-sitter` and `tree-sitter-typescript`.
  Without it, editing a TypeScript file is an error that says what to install, before anything
  is written, as for YAML.
- **Files:** `.ts`, `.mts`, `.cts` and `.tsx`, the last with its own grammar.
- **A file that doesn't parse isn't edited**, as in Python
  ([ADR-0014](0014-edit-backends.md)). tree-sitter can't say whether the file is wrong or the
  grammar is behind, so the message allows for both. The known gaps are listed below.

**`AddImport` is shared.** Its shape carries over, a module and optionally names, and TypeScript's
other forms fit in what it already accepts:

| `AddImport("a.ts", …)` | Adds |
|---|---|
| `"./users", ["a", "b as c"]` | `import { a, b as c } from "./users";` |
| `"react", ["default as React"]` | `import React from "react";` |
| `"./users", ["type User"]` | `import type { User } from "./users";` |
| `"node:path as path"` | `import * as path from "node:path";` |
| `"./polyfills"` | `import "./polyfills";` |

`default as React` is TypeScript's own way to write a default import in braces.

**Already there** follows [ADR-0013](0013-add-import-rules.md): a top-level import binds the same
name to the same export of the same module, compared as written (`"./users"` isn't
`"./users.js"`). In addition:

- An ordinary import provides the type too. A type-only import doesn't provide the value.
- A name that's already imported from elsewhere, or only as a type, is a **conflict**. Python lets
  a later import rebind a name; TypeScript rejects the file.
- So is a name the file **declares** at its top level, if the import and the declaration share a
  meaning, which is TypeScript's own rule (TS2440):

  | The file has | `x` | `type x` | `* as x` |
  |---|---|---|---|
  | `const x`, `function x` | conflict | fine | conflict |
  | `class x`, `enum x`, `import x = A.B` | conflict | conflict | conflict |
  | `interface x`, `type x = …` | let through | conflict | fine |
  | `namespace x` with values in it | conflict | fine | conflict |
  | `namespace x` with only types in it | fine | fine | conflict |
  | `export const x`, `export namespace x` with values | conflict | conflict | conflict |
  | `export interface x`, `export type x = …` | let through | conflict | conflict |

  The last two rows are TS2395: TypeScript would merge the two, but only one is exported. A separate
  `export { x }` doesn't count, and other exported declarations follow the rows above.
  `export default interface x` is like `export interface x`, though the error is TS2652.

  An ordinary import counts as a value, and `type x` as a type, since only the module can say what
  `x` really is. That's why `import { x }` next to `interface x` is let through: it's an error only
  if the module's `x` is a type.

  A few rare cases differ from TypeScript. Let through, though it rejects them: `using x`, a `var x`
  inside a top-level `if`, `for` or `try`, and a namespace with only statements or `export { … }` in
  it. A conflict, though it accepts them: `export import x = A.B`, and a namespace that has only
  namespaces of types in it.
- One op can't give two things the same name; that's a `PlanError`. `T` with `type T` is just `T`.

**Where it goes:**

- Missing names join an import of the same module, in its layout. A default joins an import
  without one. Types join an `import type { … }` if there is one. Imports with attributes
  (`with { type: "json" }`) are left alone.
- A new statement goes after the imports at the top. Without any, it goes after directives
  (`"use client"`), the header, and comments that only work at the top (`#!`, `///`,
  `@ts-nocheck`, `@jsx…`, `@jest-…` and `@vitest-…`, at the start of any line of the comment), and
  before a comment that belongs to the code below it. A tag in the middle of a line
  (`/** Notes. @jsxImportSource preact */`) isn't recognized, though TypeScript reads it: the
  comment then stays with the code, and the import above it turns the tag off.
- It uses the quotes of the file's imports or strings, and leaves out the semicolon if the file
  does. Functions, classes and other statements that need no semicolon don't count either way.
  Imports aren't sorted.

**Syntax the grammar can't read yet.** A file with any of these can't be edited. Most are rare in
source files and common in generated `.d.ts` files:

- `export type * from "./a"` and `export type * as A from "./a"`
- `import("./a").B<T>` and `import("./a").B[]` as types (`import("./a").B` is fine)
- `in` and `out` on type parameters (`interface Box<in out T>`)
- `export default function (): void;`, without a name or a body
- a member named `abstract` in an interface
- `global { … }` inside `declare module "…"`
- `import defer * as a from "./a"`

**Changes to the shared parts:**

- `AddImport` checks Python's naming rules only for `.py` and `.pyi` files. Another language's
  rules belong to its backend, which reports a bad name when the plan is applied, still before
  anything is written. The op moved from `ops/python.py` to `ops/imports.py`.
- The manifest records every import in one form (`from ./users import a`), so its format is
  unchanged. Backends may define `describe(op)`, and TypeScript's shows the import as TypeScript
  in messages and `joinwright status`.
- When a hand-edited import can't be put back, because its name now means something else, the
  error gives the reason and doesn't suggest `--overwrite`, which can't fix it. That also applies
  to any other edit that can't replace what's there.

## Alternatives considered

- **A separate `AddTypeScriptImport`.** Free to have fields for default and type imports, but
  authors would learn one op per language, and the op's behavior (already there, joining,
  placement) is the same.
- **`default=` and `type_only=` fields on `AddImport`.** They'd mean nothing in Python, and
  `type_only` applies to each name, not to the statement.
- **Edit files with syntax errors**, as tree-sitter could. An edit next to code it misread could
  go to the wrong place.
- **The TypeScript compiler**, through Node. Always up to date, but it needs Node in every
  environment that runs joinwright, and starts slowly.
- **JavaScript files too.** The grammar reads most of them, but `require` and Flow need decisions
  of their own. Left for later.

## Consequences

- Adding a language means a grammar and a backend. The op, the engine and the manifest stay as
  they are.
- New TypeScript syntax can't be edited around until the grammar supports it. The grammar's last
  release is from November 2024; the [roadmap](../roadmap.md) says when to look at another.
- A generator can't tell whether a project is Python or TypeScript from the op alone; the path's
  extension decides, as for every edit.
