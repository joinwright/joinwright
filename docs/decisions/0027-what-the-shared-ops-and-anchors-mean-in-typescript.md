# 0027: What the shared ops and anchors mean in TypeScript

- **Status:** Accepted (maintainer decision in PR #26)
- **Date:** 2026-12-23
- **Phase:** 8

## Context

[ADR-0015](0015-anchors-and-code-ops.md) shared the anchors, `InsertInto` and `AppendToList`
between languages before there was a second one, and left it to Phase 8 to find out whether
`Class`, `Function` and `Variable` carry over. If they don't, this is the time to split them,
before many generators depend on them. [ADR-0026](0026-typescript-edits-with-tree-sitter.md)
covers parsing and imports.

## Decision

**The ops and anchors keep their shape.** Everything TypeScript needed fits in how a backend reads
them. What each anchor means there:

| Anchor | In TypeScript |
|---|---|
| `Module()` | The file. Its start is after the directives and imports at the top. |
| `Class(name)` | A `class`, or a variable that holds one. |
| `Function(name)` | A `function`, a method, a getter or setter, the `constructor`, or a variable or class field that holds a function: `const f = () => { … }`. |
| `Variable(name)` | A `const`, `let` or `var`, or a class field. One that holds a function or class is found this way too. |
| `Statement(code)` | A statement, or a member of the class it's `within`. |

- `export`, `declare`, `async`, `static` and decorators make no difference.
- **`const f = () => …` is a `Function`**, because people switch between the two forms without
  meaning anything by it, and a generator can't know which a project uses. Only a function with a
  body in braces has a start and an end. For `const f = () => 1`, they're an `AnchorError`.
- Overloads are one function with their implementation: code before it goes above the first.
- Interfaces, enums, types and namespaces have no anchor. Looking for one as a `Class` says what it
  is: `'Props' is an interface there`.
- As in Python, definitions inside `if` or `try` aren't found, nor are assignments without a
  declaration (`module.exports = […]`) or `export default […]`, which has no name.

**Compared by meaning** is what a formatter can't change. Comments, layout, semicolons, trailing
commas, the kind of quotes, quotes around a key or member's name, `x => y` or `(x) => y`, `new A`
or `new A()`, how a number is written (`.5` or `0.5`), a leading `|`, and parentheses that only
group are left out. `(a?.b).c` keeps its parentheses, which do matter.

**A name can't be declared twice.** Python only protects functions and classes, since a second
assignment is normal there. TypeScript rejects a second `const`, `interface` or `type` too, so
inserting any declaration whose name is taken is a `ConflictError`. Things that TypeScript lets
share a name can be inserted: `type A` next to `const A`, a setter next to its getter, and a static
member next to an instance one. A name the file imports is a conflict by the rule in ADR-0026, and
so is a `const`, `let`, `class` or `enum` with the name of a parameter of the function it goes into.
Namespaces are always let in, since they can add to most things. TypeScript rejects a few of those,
such as a namespace with values above the class it adds to. Two interfaces, or a class and an
interface, are a conflict although TypeScript would merge them, since that's rarely what a generator
means.

That also lets the manifest follow more of them on a re-run: a `const LIMIT = 10` that a generator
inserted becomes `const LIMIT = 20` in place, as a function does.

**`AppendToList`** needs an array literal, also with `as const`, `satisfies …` or a cast around it.

**Layout:**

- Inserted code takes the file's indentation, tabs or spaces, at every level. Lines inside a
  template string stay as they are, since their spaces are part of the string.
- Functions with a body, classes, interfaces and enums get one blank line on each side, everywhere.
  So do imports and directives, from other code.
- `{}` and `{ a(); }` are opened up onto lines of their own.
- Code goes in as the generator wrote it, semicolons included. One is added only where two
  statements would otherwise be read as one, such as `a()` followed by `[b].map(f)`.
- A `;` that starts a line, as in `;[b].map(f)`, belongs to that line and stays there. Prettier
  writes it that way without semicolons. The parser counts it as the end of the statement above, and
  puts the comment after a statement inside it; `parts` in `_typescript_syntax.py` corrects both.

### What the abstraction got right

- **Ops as data, applied by the backend for the file.** The engine, the manifest, re-runs,
  `status`, `--keep` and `--overwrite` work for TypeScript without a change for it in this PR.
- **`Statement(code)`.** Code in the file's own language is an anchor every language has.
  It also reaches what has no anchor of its own.
- **`within=`** carries over to methods, arrow functions and nested functions.
- **Optional backend methods** (`identity`, `equivalent`, `describe`): each language says what
  counts as the same definition.

### What it got wrong

- **`AddImport` knew Python's rules**, and imports were shown in Python's syntax. Fixed in
  ADR-0026.
- **Hand-edit errors suggested `--overwrite`** for edits that can't replace anything. Fixed in
  ADR-0026.
- **The errors for anchors were in the Python backend**, though nothing in them is about Python.
  They're now in `backends/_anchors.py`, and both backends use them.
- **The anchors are Python's kinds of definition.** Interfaces and object literals are as common in
  TypeScript as classes and lists, and generators will want to add a property to them. That
  needs new anchors or ops, not changes to these, so it's on the
  [roadmap](../roadmap.md) until a generator needs it.
- **`"end"` of a function** is after its `return` in both languages, where code never runs. It's
  documented, and `Statement("return app", within=…)` is the way around it. Making `"end"` stop
  before a last `return` would change what it means in Python.
- **"Generic tree-sitter backend"** in the plan promised too much. Splices, positions and
  comma-separated lists are shared (`_tree_sitter.py`). What an anchor matches, what's equal, and
  where semicolons matter is TypeScript's own. No tree-sitter queries were needed: anchors only look
  at the statements directly in a body.

## Alternatives considered

- **Separate TypeScript anchors** (`Method`, `ArrowFunction`, `Field`). Exact, but a generator would
  have to know how each project writes its functions.
- **`Class` also finds interfaces.** One less thing to add later, but `InsertInto` a `Class` would
  then take methods for one and signatures for the other.
- **Adding semicolons to inserted code when the file uses them.** A formatter does it better, and
  `[tool.joinwright.format]` can run one.
- **Letting a second declaration in**, as in Python. The result doesn't compile, and running the
  generator's next version would add a third.

## Consequences

- A generator can use the same ops for a Python and a TypeScript file. The code in them is still in
  the file's language.
- Another tree-sitter language needs its own version of `_typescript_code.py`. If a third one repeats
  much of it, that's the time to share more.
- An insertion that a user reformats with Prettier is still found on the next run.
- The parser reads a few things differently from `tsc`. Insertions in about 4,000 places in real
  files were compared with `tsc`'s own parser, with semicolons and without, and more in files
  formatted with Prettier.
- `Function("x")` for a getter and its setter is ambiguous, and `within=` doesn't help. A
  `Statement` with the whole getter does, for code before or after it.
