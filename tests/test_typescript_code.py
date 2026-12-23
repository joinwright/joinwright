"""InsertInto and AppendToList in the TypeScript backend, and what anchors mean there."""

import difflib
import textwrap
from dataclasses import dataclass
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from joinwright import Context, Generator, NoOptions, Plan, generator, ops
from joinwright._plan import Operation
from joinwright.anchors import Anchor, Class, Function, Module, Statement, Variable
from joinwright.backends._typescript import TypeScriptBackend
from joinwright.backends._typescript_code import _Finder
from joinwright.backends._typescript_syntax import comments, parse, shape
from joinwright.errors import (
    AmbiguousAnchorError,
    AnchorError,
    AnchorNotFoundError,
    ConflictError,
    HandEditError,
    ParseError,
    PlanError,
)
from joinwright.testing import Project

backend = TypeScriptBackend()


def _apply(source: str, op: Operation) -> str:
    """Apply ``op``, check the result parses, and that applying it again changes nothing."""
    result = backend.apply(source, op)
    backend.validate(result, "src/app.ts")
    assert backend.apply(result, op) == result, f"not idempotent: {op}"
    return result


def _insert(
    anchor: Anchor, code: str, position: ops.Position = "end", *, replace: bool = False
) -> ops.InsertInto:
    return ops.InsertInto("src/app.ts", anchor, code, position=position, replace=replace)


def _append(anchor: Variable, value: str) -> ops.AppendToList:
    return ops.AppendToList("src/app.ts", anchor, value)


MAIN = """\
import express from "express";

const routes = [
  "/health", // always on
];

const app = express(); // the app
app.use(express.json());

/** Users. */
@Injectable()
export class Users {
  // Loaded users.
  private items: string[] = [];

  constructor(private db: Db) {}

  /** Load them. */
  async load(): Promise<void> {
    this.items = await this.db.all();
  }

  onChange = () => {
    this.load();
  };
}

export const start = async () => {
  app.listen(3000);
};

export default function main() {
  "use server";
  return start();
}
"""

INSERT = [
    pytest.param(
        _insert(Module(), 'app.use("/users", users);'),
        """\
        @@
         }
        +
        +app.use("/users", users);
        """,
        id="module end, after a function",
    ),
    pytest.param(
        _insert(Module(), "const debug = true;", "start"),
        """\
        @@

        +const debug = true;
         const routes = [
        """,
        id="module start is after the imports",
    ),
    pytest.param(
        _insert(Statement("app.use( express.json( ) )"), "app.use(cors());", "after"),
        """\
        @@
         app.use(express.json());
        +app.use(cors());

        """,
        id="after a statement, compared by meaning",
    ),
    pytest.param(
        _insert(Variable("app"), "// Time requests.\nconst timing = true;", "before"),
        """\
        @@

        +// Time requests.
        +const timing = true;
         const app = express(); // the app
        """,
        id="before a variable, with a comment",
    ),
    pytest.param(
        _insert(Class("Users"), "function helper() {}", "before"),
        """\
        @@
         app.use(express.json());
        +
        +function helper() {}

        """,
        id="before a class, its comment and its decorator",
    ),
    pytest.param(
        _insert(Class("Users"), "async save() {\n    await this.db.save();\n}"),
        """\
        @@
           };
        +
        +  async save() {
        +    await this.db.save();
        +  }
         }
        """,
        id="class end, a method, in the file's indentation",
    ),
    pytest.param(
        _insert(Class("Users"), "count = 0;", "start"),
        """\
        @@
         export class Users {
        +  count = 0;
           // Loaded users.
        """,
        id="class start, a field",
    ),
    pytest.param(
        _insert(Class("Users").function("constructor"), "this.load();"),
        """\
        @@

        -  constructor(private db: Db) {}
        +  constructor(private db: Db) {
        +    this.load();
        +  }

        """,
        id="an empty body",
    ),
    pytest.param(
        _insert(Class("Users").function("load"), "this.items = [];", "start"),
        """\
        @@
           async load(): Promise<void> {
        +    this.items = [];
             this.items = await this.db.all();
        """,
        id="a method",
    ),
    pytest.param(
        _insert(Class("Users").function("onChange"), "log();"),
        """\
        @@
             this.load();
        +    log();
           };
        """,
        id="a field that holds a function",
    ),
    pytest.param(
        _insert(Class("Users").variable("items"), "private total = 0;", "after"),
        """\
        @@
           private items: string[] = [];
        +  private total = 0;

        """,
        id="after a field",
    ),
    pytest.param(
        _insert(Function("start"), "if (debug) {\n    log();\n}"),
        """\
        @@
           app.listen(3000);
        +  if (debug) {
        +    log();
        +  }
         };
        """,
        id="a variable that holds a function",
    ),
    pytest.param(
        _insert(Function("main"), "log();", "start"),
        """\
        @@
           "use server";
        +
        +  log();
           return start();
        """,
        id="function start is after the directives",
    ),
    pytest.param(
        _insert(Statement("return start();", within=Function("main")), "log();", "before"),
        """\
        @@
           "use server";
        +
        +  log();
           return start();
        """,
        id="a statement within a function",
    ),
    pytest.param(
        _insert(
            Statement("private items: string[] = []", within=Class("Users")), "n = 1;", "before"
        ),
        """\
        @@
         export class Users {
        +  n = 1;
           // Loaded users.
        """,
        id="a member as a statement within a class",
    ),
]


def _diff(before: str, after: str) -> str:
    """The changed lines with one line of context; hunk headers shortened to ``@@``."""
    lines = difflib.unified_diff(before.splitlines(), after.splitlines(), n=1, lineterm="")
    # Blank context lines lose their space, as textwrap.dedent does in the expected text.
    return "".join(
        "@@\n" if line.startswith("@@") else f"{line.rstrip()}\n" for line in list(lines)[2:]
    )


@pytest.mark.parametrize(("op", "expected"), INSERT)
def test_insert_into(op: ops.InsertInto, expected: str) -> None:
    assert _diff(MAIN, _apply(MAIN, op)) == textwrap.dedent(expected)


LAYOUTS = [
    ("an empty file", "", Module(), "x();", "end", "x();\n"),
    ("only a comment", "// Hi.\n", Module(), "x();", "start", "// Hi.\n\nx();\n"),
    ("no line break at the end", "a();", Module(), "x();", "end", "a();\nx();"),
    ("only imports", 'import "a";\n', Module(), "x();", "start", 'import "a";\n\nx();\n'),
    (
        "code directly below the imports",
        'import "a";\na();\n',
        Module(),
        "x();",
        "start",
        'import "a";\n\nx();\na();\n',
    ),
    (
        "after a directive",
        '"use client";\na();\n',
        Module(),
        "x();",
        "start",
        '"use client";\n\nx();\na();\n',
    ),
    (
        "below a comment that stays on top",
        "// @ts-nocheck\n// About a.\na();\n",
        Module(),
        "x();",
        "start",
        "// @ts-nocheck\n\nx();\n// About a.\na();\n",
    ),
    (
        "below a comment that stays on top, on the same line",
        "/* @jsx h */ a();\n",
        Module(),
        "x();",
        "start",
        "/* @jsx h */\nx();\na();\n",
    ),
    ("after a stray semicolon", ";a();\n", Statement("a()"), "x();", "after", ";a();\nx();\n"),
    (
        "a ; on a line of its own",
        ";\na();\n",
        Statement("a()"),
        "x();",
        "before",
        ";\n\nx();\na();\n",
    ),
    (
        "after a comment on the line before",
        "a(); // about a\nb();\n",
        Statement("b()"),
        "x();",
        "before",
        "a(); // about a\nx();\nb();\n",
    ),
    (
        "a comment after a closing brace without a semicolon",
        "const f = () => {} // f\n",
        Function("f"),
        "x()",
        "end",
        "const f = () => {\n  x()\n} // f\n",
    ),
    ("an empty class", "class A {}\n", Class("A"), "x = 1;", "end", "class A {\n  x = 1;\n}\n"),
    (
        "an empty class on two lines",
        "class A {\n\n}\n",
        Class("A"),
        "x = 1;",
        "end",
        "class A {\n  x = 1;\n}\n",
    ),
    (
        "a body with only a comment",
        "class A {\n    // Nothing yet.\n}\n",
        Class("A"),
        "x = 1;",
        "end",
        "class A {\n    // Nothing yet.\n    x = 1;\n}\n",
    ),
    (
        "a comment after the brace",
        "class A { // why\n  a = 1;\n}\n",
        Class("A"),
        "x = 1;",
        "start",
        "class A { // why\n  x = 1;\n  a = 1;\n}\n",
    ),
    (
        "a body on one line, at its end",
        "class A { a = 1; }\n",
        Class("A"),
        "x = 1;",
        "end",
        "class A {\n  a = 1;\n  x = 1;\n}\n",
    ),
    (
        "a body on one line, at its start",
        "class A { a = 1; }\n",
        Class("A"),
        "x = 1;",
        "start",
        "class A {\n  x = 1;\n  a = 1;\n}\n",
    ),
    (
        "code after the brace, on several lines",
        "class A { a = 1;\n  b = 2;\n}\n",
        Class("A"),
        "x = 1;",
        "start",
        "class A {\n  x = 1;\n  a = 1;\n  b = 2;\n}\n",
    ),
    (
        "code before the closing brace",
        "class A {\n  a = 1; }\n",
        Class("A"),
        "x = 1;",
        "end",
        "class A {\n  a = 1;\n  x = 1;\n}\n",
    ),
    (
        "after one of several statements on a line",
        "a(); b(); // both\nc();\n",
        Statement("a()"),
        "x();",
        "after",
        "a(); b(); // both\nx();\nc();\n",
    ),
    (
        "before one of several statements on a line",
        "a(); b();\nc();\n",
        Statement("b()"),
        "x();",
        "before",
        "x();\na(); b();\nc();\n",
    ),
    (
        "tabs",
        "function f() {\n\tif (a) {\n\t\tb();\n\t}\n}\n",
        Function("f"),
        "for (;;) {\n    x();\n}",
        "end",
        "function f() {\n\tif (a) {\n\t\tb();\n\t}\n\tfor (;;) {\n\t\tx();\n\t}\n}\n",
    ),
    (
        "a function that isn't followed by a blank line",
        "a();\nb();\n",
        Statement("a()"),
        "function x() {}",
        "after",
        "a();\n\nfunction x() {}\n\nb();\n",
    ),
    (
        "before overloads",
        "function f(): void;\nfunction f(a?: any) {}\n",
        Function("f"),
        "x();",
        "before",
        "x();\n\nfunction f(): void;\nfunction f(a?: any) {}\n",
    ),
    (
        "in the implementation of overloads",
        "function f(): void;\nfunction f(a?: any) {}\n",
        Function("f"),
        "x();",
        "end",
        "function f(): void;\nfunction f(a?: any) {\n  x();\n}\n",
    ),
    (
        "a class in a variable",
        "const A = class {};\n",
        Class("A"),
        "x = 1;",
        "end",
        "const A = class {\n  x = 1;\n};\n",
    ),
    (
        "within a function in a class",
        "class A {\n  f() {\n    const g = function () {};\n  }\n}\n",
        Function("g", within=Class("A").function("f")),
        "x();",
        "end",
        "class A {\n  f() {\n    const g = function () {\n      x();\n    };\n  }\n}\n",
    ),
    (
        "names in quotes",
        'class A {\n  "a-b"() {}\n  [c]() {}\n}\n',
        Class("A").function("a-b"),
        "x();",
        "end",
        'class A {\n  "a-b"() {\n    x();\n  }\n  [c]() {}\n}\n',
    ),
    (
        "lines inside a string keep their spaces",
        "function f() {\n    a();\n}\n",
        Function("f"),
        "b(`\n  x\n`, {\n  c: 1,\n\n  d: 2,\n});",
        "end",
        "function f() {\n    a();\n    b(`\n  x\n`, {\n        c: 1,\n\n"
        "        d: 2,\n    });\n}\n",
    ),
]


@pytest.mark.parametrize(
    ("before", "anchor", "code", "position", "after"),
    [layout[1:] for layout in LAYOUTS],
    ids=[layout[0] for layout in LAYOUTS],
)
def test_insert_into_layouts(
    before: str, anchor: Anchor, code: str, position: ops.Position, after: str
) -> None:
    assert _apply(before, _insert(anchor, code, position)) == after


@pytest.mark.parametrize(
    ("before", "anchor", "code", "position", "after"),
    [
        ("a()\nb()\n", Statement("a()"), "(x)()", "after", "a();\n(x)()\nb()\n"),
        ("a() // a\n", Module(), "[x].map(f)", "end", "a(); // a\n[x].map(f)\n"),
        ("a()\nb()\n", Statement("b()"), "`x`", "before", "a();\n`x`\nb()\n"),
        ("a();\n[b].map(f)\n", Statement("a()"), "x() // x", "after", None),
        ("class A {\n  a = 1\n}\n", Class("A"), "['x'] = 1", "end", None),
        ("export default function () {}\n", Module(), "(x)()", "end", None),
        ("function f() {}\n", Module(), "(x)()", "end", "function f() {}\n\n(x)()\n"),
        ("class A {\n  f() {}\n}\n", Class("A"), "*x() {}", "end", None),
    ],
    ids=[
        "the statement before",
        "before its comment",
        "above a statement",
        "the new statement",
        "a field",
        "an unnamed default export",
        "not after a function",
        "not after a method",
    ],
)
def test_statements_without_semicolons_stay_apart(
    before: str, anchor: Anchor, code: str, position: ops.Position, after: str | None
) -> None:
    expected = (
        after
        or {
            "x() // x": "a();\nx(); // x\n[b].map(f)\n",
            "['x'] = 1": "class A {\n  a = 1;\n  ['x'] = 1\n}\n",
            "(x)()": "export default function () {};\n(x)()\n",
            "*x() {}": "class A {\n  f() {}\n\n  *x() {}\n}\n",
        }[code]
    )
    assert _apply(before, _insert(anchor, code, position)) == expected


@pytest.mark.parametrize(
    "statement",
    [
        "if (a) b = {}",
        "if (a) b()\nelse c = {}",
        "for (const a of b) c = {}",
        "for (;;) a = {}",
        "while (a) b = {}",
        "label: a = {}",
        "if (a) for (;;) b = {} // b",
    ],
)
@pytest.mark.parametrize("code", ["[1].map(f)", "(x)()", "`x`"])
def test_a_statement_without_braces_gets_a_semicolon(statement: str, code: str) -> None:
    ended = statement.replace("{}", "{};")
    assert _apply(f"{statement}\n", _insert(Module(), code)) == f"{ended}\n{code}\n"
    above = _insert(Module(), statement, "start")
    assert _apply(f"{code}\n", above) == f"{ended}\n{code}\n"


@pytest.mark.parametrize("statement", ["if (a) {}", "if (a) {} else {}", "a: {}", "for (;;) {}"])
def test_a_block_gets_no_semicolon(statement: str) -> None:
    assert _apply(f"{statement}\n", _insert(Module(), "(x)()")) == f"{statement}\n(x)()\n"


LEADING = [
    ("a = 1\n;(b).c()\n", Statement("(b).c()"), "before", "a = 1\nx()\n;(b).c()\n"),
    ("a = 1\n;[b].c()\n", Statement("a = 1"), "after", "a = 1\nx()\n;[b].c()\n"),
    ("a = 1 // a\n;[b].c()\n", Statement("a = 1"), "after", "a = 1 // a\nx()\n;[b].c()\n"),
    (
        "a = 1 // a\n// About b.\n;[b].c()\n",
        Statement("[b].c()"),
        "before",
        "a = 1 // a\nx()\n// About b.\n;[b].c()\n",
    ),
    ("a = 1\n;[b].c()\n", Module(), "end", "a = 1\n;[b].c()\nx()\n"),
    (";[b].c()\n", Module(), "start", "x()\n;[b].c()\n"),
    (
        "import f from 'f'\n\n;[1].map(f)\n",
        Module(),
        "start",
        "import f from 'f'\n\nx()\n;[1].map(f)\n",
    ),
    (
        "function f() {}\n;[1].map(f)\n",
        Function("f"),
        "after",
        "function f() {}\n\nx()\n;[1].map(f)\n",
    ),
    ("if (a) b = 1\n;[b].c()\n", Statement("[b].c()"), "before", "if (a) b = 1\nx()\n;[b].c()\n"),
    # Not at the start of a statement's line: it ends the one above it.
    ("a = 1\n;\nb()\n", Statement("a = 1"), "after", "a = 1\n;\nx()\nb()\n"),
    ("for (;;)\n;[b].c()\n", Statement("[b].c()"), "after", "for (;;)\n;[b].c()\nx()\n"),
]


@pytest.mark.parametrize(("source", "anchor", "position", "expected"), LEADING)
def test_a_semicolon_that_starts_a_line_stays_there(
    source: str, anchor: Anchor, position: ops.Position, expected: str
) -> None:
    assert _apply(source, _insert(anchor, "x()", position)) == expected
    if isinstance(anchor, Statement):  # in a function too
        within = Statement(anchor.code, within=Function("g"))
        wrapped, result = (
            f"function g() {{\n{textwrap.indent(text, '  ')}}}\n" for text in (source, expected)
        )
        assert _apply(wrapped, _insert(within, "x()", position)) == result


def test_a_semicolon_that_starts_a_line_in_a_class() -> None:
    source = "class A {\n  a = 1\n  ;['b'] = 2\n}\n"
    op = _insert(Class("A").variable("a"), "x = 3", "after")
    assert _apply(source, op) == "class A {\n  a = 1\n  x = 3\n  ;['b'] = 2\n}\n"


def test_replacing_above_a_semicolon_that_starts_a_line() -> None:
    op = _insert(Module(), "const a = 2", replace=True)
    assert _apply("const a = 1\n;[1].map(f)\n", op) == "const a = 2\n;[1].map(f)\n"


def test_code_on_the_line_where_a_comment_ends() -> None:
    op = _insert(Statement("a()"), "x()", "after")
    assert _apply("a(); /* two\nlines */ b()\n", op) == "a(); /* two\nlines */\nx()\nb()\n"


@pytest.mark.parametrize("code", ["const a = 1;", "let { b } = c;", "class d {}", "enum e { A }"])
def test_the_name_of_a_parameter_is_a_conflict(code: str) -> None:
    source = "function f(a: string, { b, c: [d] }: any, ...e: any[]) {}\n"
    with pytest.raises(ConflictError, match=r"the function already has a parameter named '\w'$"):
        backend.apply(source, _insert(Function("f"), code))
    with pytest.raises(ConflictError, match=r"a parameter named 'a'"):
        backend.apply("const f = a => {};", _insert(Function("f"), "const a = 1;"))


@pytest.mark.parametrize("code", ["var a = 1;", "function a() {}", "type a = 1;", "a = 1;"])
def test_what_can_have_the_name_of_a_parameter(code: str) -> None:
    source = "function f(a: string) {}\n"
    assert code in _apply(source, _insert(Function("f"), code))


# --- what's already there --------------------------------------------------------------

ALREADY_THERE = [
    _insert(Module(), "app.use(express . json())"),
    _insert(Module(), "const routes = ['/health']"),
    _insert(Module(), "const app = express();\napp.use(express.json());"),
    _insert(Module(), "export const start = async () => { app.listen(3000) }"),
    _insert(Class("Users"), "constructor(private db: Db,) {}", "start"),
    _insert(Class("Users"), "onChange = (() => { this.load() })"),
    _insert(Function("main"), "return start(); // moved, but still there", "start"),
]


@pytest.mark.parametrize("op", ALREADY_THERE, ids=[op.code for op in ALREADY_THERE])
def test_code_already_in_the_body_is_a_no_op(op: ops.InsertInto) -> None:
    assert backend.apply(MAIN, op) == MAIN


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("f('a', \"it's\", 'b\"c')", 'f("a", \'it\\\'s\', "b\\"c",);'),
        ("const o = { 'a': 1, b }", "const o = {\n  a: 1, // a\n  b,\n};"),
        ("g(x => x)", "g((x) => x);"),
        ("type T = 'a' | 'b'", 'type T =\n  | "a"\n  | "b";'),
        ("type T = { a: 1, b: 2 }", "type T = {\n  a: 1;\n  b: 2;\n};"),
        ("type T = (A | B)[]", "type T = (A | B)[];"),
        ("const x = (a + b)", "const x = a + b;"),
        ("class A { f() {}; }", "class A {\n  f() {}\n}"),
        ("{};", "{}"),
        (
            'interface A { "a": string, "b"(): void }',
            "interface A {\n  a: string;\n  b(): void;\n}",
        ),
        ('type A = { "a": string }', "type A = { a: string };"),
        ('enum E { "X" = 1, "Y" }', "enum E {\n  X = 1,\n  Y,\n}"),
        ('const o = { "a"() {}, get "b"() {} }', "const o = { a() {}, get b() {} };"),
        ('const { "a": b, "c": d = 1 } = e', "const { a: b, c: d = 1 } = e;"),
        ("class A { 'a' = 1; 'b'() {} }", "class A {\n  a = 1;\n  b() {}\n}"),
        ("new Date", "new Date();"),
        ("f(.5, 0XFF, 1.50, 2., 1E+5, 1.0e10)", "f(0.5, 0xff, 1.5, 2, 1e5, 1e10);"),
    ],
)
def test_formatting_doesnt_change_the_meaning(one: str, other: str) -> None:
    assert _shape(one) == _shape(other)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("(a?.b).c", "a?.b.c"),
        ("(a + b) * c", "a + b * c"),
        ('("use strict")', '"use strict"'),
        ("[1,,]", "[1,]"),
        ("`a b`", "`a  b`"),
        ("f('a')", "f(`a`)"),
        ("const a = 1", "let a = 1"),
        ("f(1.05)", "f(1.5)"),
        ("({ 'a-b': 1 })", "({ a: 1 })"),
        ("({ a: 'b' })", "({ a: b })"),
        ("enum E { X = 'a' }", "enum E { X = a }"),
        ("f(a)", "f(...a)"),
    ],
)
def test_different_code_isnt_the_same(one: str, other: str) -> None:
    assert _shape(one) != _shape(other)


def _shape(code: str) -> list[tuple[str, str]]:
    tree = parse(code, "a.ts")
    return shape(tree, tree.root)


@pytest.mark.parametrize(
    ("source", "code"),
    [
        ("function f() {}", "function f() { return 1; }"),
        ("const f = () => {};", "function f() {}"),
        ("const a = 1;", "const a = 2;"),
        ("const { a, b: [c] } = d;", "let c;"),
        ("interface A { a: 1 }", "interface A { b: 1 }"),
        ("class A {}", "type A = 1;"),
        ("export const a = 1;", "const a = 1;"),
    ],
)
def test_a_name_cant_be_declared_twice(source: str, code: str) -> None:
    with pytest.raises(ConflictError, match=r"the module already defines '\w+', differently"):
        backend.apply(source, _insert(Module(), code))


def test_a_conflict_says_what_to_do() -> None:
    with pytest.raises(ConflictError) as exc_info:
        backend.apply(MAIN, _insert(Class("Users"), "load() {}"))
    assert str(exc_info.value) == (
        "InsertInto 'src/app.ts': class 'Users' already defines 'load', differently from the"
        " code to insert, and joinwright won't add a second definition."
    )
    assert exc_info.value.hint == (
        "Rename or remove the existing 'load' in src/app.ts and run again."
    )
    with pytest.raises(ConflictError, match=r"the module already defines 'export default'"):
        backend.apply(MAIN, _insert(Module(), "export default 1;"))


@pytest.mark.parametrize(
    ("source", "anchor", "code"),
    [
        ("const A = 1;", Module(), "type A = 1;"),
        ("export const A = z();", Module(), "export type A = z<typeof A>;"),
        ("class A {}", Module(), "namespace A {}"),
        ("export default interface A {}", Module(), "export default 1;"),
        ("class A { get a() { return 1; } }", Class("A"), "set a(b) {}"),
        ("class A { a() {} }", Class("A"), "static a() {}"),
        ("function f() {}", Function("f"), "const f = 1;"),
        ('import type { a } from "a";', Module(), "const a = 1;"),
        ('import { a } from "a";\nfunction f() {}', Function("f"), "const a = 1;"),
    ],
)
def test_names_that_go_together(source: str, anchor: Anchor, code: str) -> None:
    assert _apply(source, _insert(anchor, code)) != source


def test_a_name_the_file_imports_is_a_conflict() -> None:
    with pytest.raises(ConflictError) as exc_info:
        backend.apply(MAIN, _insert(Module(), "const express = 1;"))
    assert str(exc_info.value) == (
        "InsertInto 'src/app.ts': the file already imports 'express', from 'express', so it"
        " can't declare another"
    )
    assert exc_info.value.hint == "Rename or remove the import in src/app.ts and run again."


# --- replacing a definition ------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "anchor", "code", "expected"),
    [
        (
            "// About f.\nexport const f = () => {\n    a();\n};\nb();\n",
            Module(),
            "// New.\nexport function f() {\n  c();\n}",
            "// About f.\nexport function f() {\n    c();\n}\nb();\n",
        ),
        ("const a = 1;\n", Module(), "const a = 2;", "const a = 2;\n"),
        ("const a = 1;\n[b].c();\n", Module(), "const a = 2", "const a = 2;\n[b].c();\n"),
        (
            "class A {\n  f() {}\n  static f() {}\n}\n",
            Class("A"),
            "static f() {\n  a();\n}",
            "class A {\n  f() {}\n  static f() {\n    a();\n  }\n}\n",
        ),
    ],
)
def test_replace(source: str, anchor: Anchor, code: str, expected: str) -> None:
    assert _apply(source, _insert(anchor, code, replace=True)) == expected


@pytest.mark.parametrize(
    ("source", "code"),
    [
        ("const a = 1, b = 2;", "const a = 3;"),
        ("const a = 1;", "const a = 2, b = 3;"),
        ("const a = 1;\ntype b = 1;", "class a {}\nclass b {}"),
        ("const a = 1;\ntype a = 1;", "class a {}"),
        ("const { a } = b;", "const a = 1;"),
    ],
)
def test_only_the_same_thing_is_replaced(source: str, code: str) -> None:
    with pytest.raises(ConflictError):
        backend.apply(source, _insert(Module(), code, replace=True))


@pytest.mark.parametrize(
    ("anchor", "code", "expected"),
    [
        (Module(), "export async function f() {}", "function 'f'"),
        (Module(), "export const f = () => 1;", "function 'f'"),
        (Module(), "const f = 1;", "variable 'f'"),
        (Module(), "export default class A {}", "class 'A'"),
        (Module(), "interface A {}", "interface 'A'"),
        (Class("A"), "private static a = 1;", "static variable 'a'"),
        (Class("A"), "@Get() get a() { return 1; }", "getter 'a'"),
        (Module(), "const a = 1, b = 2;", None),
        (Module(), "const { a } = b;", None),
        (Module(), "function a() {}\nfunction b() {}", None),
        (Module(), "a();", None),
    ],
)
def test_identity(anchor: Anchor, code: str, expected: str | None) -> None:
    assert backend.identity(_insert(anchor, code)) == expected


def test_only_insertions_have_an_identity() -> None:
    assert backend.identity(_append(Variable("a"), "1")) is None
    assert backend.describe(_append(Variable("a"), "1")) is None
    within = Statement("a = 1", within=Class("A"))
    assert backend.identity(_insert(within, "b = 1", "after")) == "variable 'b'"


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ("f('a') // x\n", 'f("a"); // x\n', True),
        ("f('a') // x\n", "f('a') // y\n", False),
        ("/*\n * a\n */\nf()", "  /*\n   * a\n   */\n  f();", True),
        ("private a = 'b'", 'private a = "b";', True),
        (
            "const a = <b c='d'>\n  e {f}\n</b>",
            'const a = (\n  <b c="d">\n    e {f}\n  </b>\n);',
            True,
        ),
        ("const a = <b>c {d}</b>", "const a = <b>c{d}</b>", False),
        ("const a = <b>c</b>", "const a = <b>\n  c\n  d\n</b>", False),
        ("const a = <b>\n  <c />\n</b>", "const a = <b><c /></b>", True),
        ("const a = { b: 'c' }", "const a = { b: c }", False),
        ("const a = <b>c {d}</b>", "const a = <T>c", False),
    ],
)
def test_equivalent(one: str, other: str, same: bool) -> None:
    assert backend.equivalent(one, other) is same


def test_equivalent_without_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(__import__("sys").modules, "tree_sitter", None)
    assert not backend.equivalent("a", "a")


# --- AppendToList ----------------------------------------------------------------------

APPEND = [
    ("[]", "[c]"),
    ("['a']", "['a', c]"),
    ("['a',]", "['a', c,]"),
    ("['a',,]", "['a',, c,]"),
    ("['a'] as const", "['a', c] as const"),
    ("(['a'] satisfies string[])", "(['a', c] satisfies string[])"),
    ("<const>[/* a */ 'a']", "<const>[/* a */ 'a', c]"),
    ("[...c]", "[...c, c]"),
    ("[\n  'a'\n]", "[\n  'a',\n  c\n]"),
    ("[\n    'a', // first\n]", "[\n    'a', // first\n    c,\n]"),
    ("[{\n  a: 1,\n}]", "[{\n  a: 1,\n}, c]"),
    ("[\n]", "[\n  c,\n]"),
    ("[\n    // Add values here.\n]", "[\n    // Add values here.\n    c,\n]"),
    ("['a'] // values", "['a', c] // values"),
    ("[ // values\n]", "[ // values\n  c,\n]"),
]


@pytest.mark.parametrize(("before", "after"), APPEND, ids=[before for before, _ in APPEND])
def test_append_to_list(before: str, after: str) -> None:
    result = _apply(f"export const X = {before};\n", _append(Variable("X"), "c"))
    assert result == f"export const X = {after};\n"


def test_append_without_a_semicolon() -> None:
    result = _apply("const X = ['a'] // values\n", _append(Variable("X"), "c"))
    assert result == "const X = ['a', c] // values\n"


def test_append_to_a_field_of_a_class() -> None:
    source = "class A {\n    static readonly hosts: string[] = [\n    ];\n}\n"
    assert _apply(source, _append(Class("A").variable("hosts"), "'a'")) == (
        "class A {\n    static readonly hosts: string[] = [\n        'a',\n    ];\n}\n"
    )


def test_a_value_on_several_lines_is_indented() -> None:
    source = "const routes = [\n    { path: '/' },\n];\n"
    value = "{ // Users.\n  path: '/users',\n  children: [\n    a,\n  ],\n}"
    assert _apply(source, _append(Variable("routes"), value)) == (
        "const routes = [\n    { path: '/' },\n    { // Users.\n        path: '/users',\n"
        "        children: [\n            a,\n        ],\n    },\n];\n"
    )


@pytest.mark.parametrize(
    "array", ["[{ a: 'b' }]", '[\n  { "a": "b", }, // here\n]', "[c, { a: 'b' }]"]
)
def test_values_already_in_the_list_are_a_no_op(array: str) -> None:
    source = f"let X = {array}\n"
    assert backend.apply(source, _append(Variable("X"), '{ a: "b" }')) == source


@pytest.mark.parametrize(
    ("source", "found"),
    [("const X = f();", "a value of type call_expression"), ("let X: string[];", "no value")],
)
def test_append_to_something_that_is_not_an_array(source: str, found: str) -> None:
    with pytest.raises(AnchorError) as exc_info:
        backend.apply(source, _append(Variable("X"), "1"))
    assert str(exc_info.value) == (
        f"AppendToList 'src/app.ts': variable 'X' has {found}, not an array literal"
    )


@pytest.mark.parametrize("value", ["a, b", "...a", "a] + [b", "a b", "a =", "// a", ","])
def test_a_value_is_one_expression(value: str) -> None:
    with pytest.raises(PlanError, match=r"value isn't a valid TypeScript expression: "):
        backend.apply("const X = [];", _append(Variable("X"), value))


# --- finding anchors -------------------------------------------------------------------

NOT_FOUND = [
    (Class("User"), "no class 'User' in the module; did you mean 'Users'?"),
    (Function("app"), "no function 'app' in the module ('app' is a variable there)"),
    (Class("Props"), "no class 'Props' in the module ('Props' is an interface there)"),
    (
        Class("Users").function("zzz"),
        "no function 'zzz' in class 'Users' (functions there: constructor, load, onChange)",
    ),
    (
        Class("Users").nested_class("A"),
        "no class 'A' in class 'Users' (there are no classes there)",
    ),
    (
        Statement("app.use(express.text())"),
        "no statement 'app.use(express.text())' in the module; did you mean"
        " 'app.use(express.json());'?",
    ),
    (Variable("x", within=Function("start")), None),
]


@pytest.mark.parametrize(("anchor", "message"), NOT_FOUND)
def test_missing_anchors_suggest_what_is_there(anchor: Anchor, message: str | None) -> None:
    with pytest.raises(AnchorNotFoundError) as exc_info:
        backend.apply(MAIN + "interface Props {}\n", _insert(anchor, "y = 1", "after"))
    expected = message or "no variable 'x' in function 'start' (there are no variables there)"
    assert str(exc_info.value) == f"InsertInto 'src/app.ts': {expected}"


def test_ambiguous_anchors_give_the_lines() -> None:
    source = "class A {\n  get a() { return 1; }\n  set a(b) {}\n}\n"
    with pytest.raises(AmbiguousAnchorError, match=r"function 'a' in class 'A' \(lines 2 and 3\)"):
        backend.apply(source, _insert(Class("A").function("a"), "b = 1;", "after"))


@pytest.mark.parametrize(
    ("source", "anchor"),
    [
        ("const f = () => 1;", Function("f")),
        ("declare function f(): void;", Function("f")),
        ("const f = () => 1;", Variable("x", within=Function("f"))),
    ],
)
def test_a_function_without_braces_has_no_start_or_end(source: str, anchor: Anchor) -> None:
    position: ops.Position = "after" if isinstance(anchor, Variable) else "end"
    with pytest.raises(AnchorError, match=r"function 'f' has no body in braces$"):
        backend.apply(source, _insert(anchor, "x();", position))


@pytest.mark.parametrize(
    ("op", "message"),
    [
        (_insert(Module(), "x();\nx = ("), r"code isn't valid TypeScript: line 2, column "),
        (_insert(Class("Users"), "a = 1;\nx = ("), r"valid TypeScript in a class: line 2, "),
        (_insert(Class("Users"), "}\nclass B {"), r"code isn't valid TypeScript in a class: "),
        (_insert(Module(), "// nothing"), r"code has no statements, only comments"),
        (_insert(Statement("x = ("), "y", "after"), r"Statement code isn't valid TypeScript"),
        (_insert(Statement("a\nb"), "y", "after"), r"must be one statement, not 2: 'a\\nb'"),
    ],
)
def test_invalid_code_is_a_plan_error(op: ops.InsertInto, message: str) -> None:
    with pytest.raises(PlanError, match=message):
        backend.apply(MAIN, op)


@dataclass(frozen=True)
class _Custom(Anchor):
    def describe(self) -> str:
        return "custom"


def test_unknown_anchors_are_not_supported() -> None:
    assert backend.supports(_insert(Class("A", within=Function("f")), "x"))
    assert not backend.supports(_insert(_Custom(), "x", "after"))


# --- the engine ------------------------------------------------------------------------


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(tmp_path)


def _save(value: int) -> Generator[NoOptions]:
    """A version of a generator that adds a method and a route."""

    @generator("save", description="Add a method and a route.")
    def save(options: NoOptions, ctx: Context) -> Plan:
        code = f"async save() {{ await {value}; }}"
        return Plan([_insert(Class("Users"), code), _append(Variable("routes"), '"/users"')])

    return save


def test_an_inserted_method_follows_the_generator(project: Project) -> None:
    project.write("src/app.ts", MAIN)
    project.assert_idempotent(_save(1))
    project.run(_save(2))
    text = project.read("src/app.ts")
    assert text.count("save()") == 1
    assert "  async save() { await 2; }\n" in text
    # Reformatted by hand: still the same code.
    project.write("src/app.ts", text.replace("{ await 2; }", "{\n    await 2\n  }"))
    assert not project.run(_save(2)).changed_paths
    project.write("src/app.ts", text.replace("await 2", "await 9"))
    with pytest.raises(HandEditError, match=r"function 'save'"):
        project.run(_save(3))
    project.run(_save(3), on_hand_edit="overwrite")
    assert "await 3" in project.read("src/app.ts")


# --- properties ------------------------------------------------------------------------

_STATEMENTS = [
    "x = 1",
    "a.b()",
    "(c)()",
    "[d].map((e) => e)",
    "`f`",
    "let g: string",
    "type H = 'h' | string",
    "function i(a: number): void",
    "declare const j: string",
    "function k() {\n  return 1\n}",
    "const l = () => {\n  m()\n}",
    "@n() class O {}",
    "export { p }",
    "export default function () {}",
    "if (q) r()",
    "if (q) r = {}",
    "for (const q of r) r = {}",
    ";[u].v()",
    ";(w as any).x = 1",
    "import s from 's'",
    "'use strict'",
    "// comment",
    "/* one */ t() // two",
    "",
]
_MEMBERS = [
    "a",
    "b = 1",
    "['c'] = 1",
    "private d: string",
    "*e() {}",
    "get f() { return 1 }",
    "@g() h = () => {}",
    "static {}",
    "i(): void",
    "// comment",
    "[key: string]: any",
    "",
]
_CASES = st.one_of(
    st.tuples(st.just(Module()), st.lists(st.sampled_from(_STATEMENTS), max_size=6)),
    st.tuples(
        st.just(Function("F")),
        st.lists(st.sampled_from(_STATEMENTS[:8] + _STATEMENTS[14:19]), max_size=5),
    ),
    st.tuples(st.just(Class("C")), st.lists(st.sampled_from(_MEMBERS), max_size=5)),
)
_INSERTED = [
    "(z)()",
    "z()",
    "z(); // z",
    "// z\nz()",
    "function z() {\n    y(`\n`)\n}",
    "`z`",
    "if (z) z = {}",
]
_INSERTED_MEMBERS = ["z = 1", "['z'] = 1;", "*z() {}", "z() {\n    y()\n}", "// z\nz: string"]


def _wrap(anchor: Anchor, body: str) -> str:
    if isinstance(anchor, Module):
        return body
    start = "class C {" if isinstance(anchor, Class) else "function F() {"
    return f"{start}\n{textwrap.indent(body, '  ')}\n}}\nafter()\n"


@given(
    case=_CASES,
    semicolons=st.booleans(),
    position=st.sampled_from(["start", "end", "before", "after"]),
    data=st.data(),
)
def test_insert_into_keeps_everything_else(
    case: tuple[Module | Class | Function, list[str]],
    semicolons: bool,
    position: ops.Position,
    data: st.DataObject,
) -> None:
    anchor, parts = case
    if semicolons:
        parts = [p if p.startswith(("//", "/*")) or p[-1:] in ("}", "") else p + ";" for p in parts]
    source = _wrap(anchor, "\n".join(parts) + "\n")
    try:
        tree = parse(source, "a.ts")
    except ParseError:  # parts that don't go together
        return
    is_class = isinstance(anchor, Class)
    code = data.draw(st.sampled_from(_INSERTED_MEMBERS if is_class else _INSERTED))
    target: Anchor = anchor
    if position in ("before", "after"):
        within = None if isinstance(anchor, Module) else anchor
        texts = [p for p in parts if p and not p.startswith("//")]
        if not texts:
            return
        target = Statement(data.draw(st.sampled_from(texts)), within=within)
    op = _insert(target, code, position)
    try:
        result = backend.apply(source, op)
    except (AnchorNotFoundError, AmbiguousAnchorError, ConflictError, PlanError):
        return
    assert backend.apply(result, op) == result
    after = parse(result, "a.ts")
    # Everything that was there is still there, in order, and the code once.
    before, now = _items(source, anchor), _items(result, anchor)
    place = next(i for i, item in enumerate([*before, None]) if item != now[i])
    assert now[:place] + now[place + 1 :] == before
    assert len(comments(after)) == len(comments(tree)) + code.count("//")


def _items(source: str, anchor: Module | Class | Function) -> list[list[tuple[str, str]]]:
    body = _Finder(parse(source, "a.ts"), "a.ts", "test").body(anchor)
    return [item.shape for item in body.items]


@given(
    elements=st.lists(st.sampled_from(["1", "'a'", "b", "{ c: 1 }", "[]", "...d"]), max_size=4),
    layout=st.sampled_from(["[{}]", "[{},]", "[\n    {},\n]", "[\n    {}\n]", "[ // a\n  {}\n]"]),
    value=st.sampled_from(["1", '"a"', "b", '{ "c": 1 }', "e", "d"]),
)
def test_append_to_list_is_idempotent(elements: list[str], layout: str, value: str) -> None:
    joiner = ",\n    " if "\n    " in layout else ", "
    text = layout.format(joiner.join(elements)) if elements else "[\n]"
    source = f"const X = {text};\n"
    result = _apply(source, _append(Variable("X"), value))
    there = [_shape(f"({element})") for element in elements if not element.startswith("...")]
    assert (result == source) == (_shape(f"({value})") in there)
