"""Backends' ``remove``: a file without what an edit put there (ADR-0032)."""

import textwrap

import pytest

from joinwright import ops
from joinwright._plan import Operation
from joinwright.anchors import Class, Function, Module, Statement, Variable
from joinwright.backends import EditBackend
from joinwright.backends._config_json import JsonBackend
from joinwright.backends._config_toml import TomlBackend
from joinwright.backends._config_yaml import YamlBackend
from joinwright.backends._python_cst import PythonBackend
from joinwright.backends._region import RegionBackend
from joinwright.backends._typescript import TypeScriptBackend
from joinwright.errors import ConflictError

BACKENDS: dict[str, EditBackend] = {
    ".py": PythonBackend(),
    ".ts": TypeScriptBackend(),
    ".tsx": TypeScriptBackend(),
    ".toml": TomlBackend(),
    ".json": JsonBackend(),
    ".yaml": YamlBackend(),
}


def _remove(source: str, op: Operation, *, there: bool = True) -> str:
    backend = BACKENDS[op.path[op.path.index(".") :]]
    if isinstance(op, ops.ReplaceRegion):
        backend = RegionBackend()
    if there:
        assert backend.apply(source, op) == source, "it isn't there"
    remove = getattr(backend, "remove")  # noqa: B009 - optional, so not in the protocol
    result: str = remove(source, op)
    return result


def _apply(source: str, op: Operation) -> str:
    if isinstance(op, ops.ReplaceRegion):
        return RegionBackend().apply(source, op)
    return BACKENDS[op.path[op.path.index(".") :]].apply(source, op)


def _text(text: str) -> str:
    return textwrap.dedent(text).lstrip("\n")


PY = _text('''
    """A module."""

    import os
    from a import (
        b,
        c,  # about c
    )
    from d import e

    # About ITEMS.
    ITEMS = [1, 2]  # two
    LONG = [
        "a",  # the first
        # about b
        "b",
    ]
    PAIR = (1,)
    NONE = []


    # About A.
    class A:
        # Above x.
        x = 1  # after x

        # About f.
        def f(self) -> int:
            # In f.
            return 1  # one

        # At the end of A.


    # Between.


    def g() -> None:
        pass


    print(os, b, c, e)
    # The end.
''')

TS = _text("""
    "use client";
    // About a.
    import a from "a";
    import { b, c } from "b"; // about b
    import type { T } from "t";
    import {
      d,
      e, // about e
    } from "d";

    // About items.
    export const items = [1, 2]; // two
    const long = [
      "a", // the first
      // about b
      "b",
    ];
    const none = [];

    /** About A. */
    class A {
      // Above x.
      x = 1; // after x

      // About f.
      f(): number {
        // In f.
        return 1; // one
      }
      // At the end of A.
    }

    // Between.

    function g() {}

    g();
    // The end.
""")

TOML = _text("""
    # The top.
    title = "x"  # the title

    # About a.
    [a]
    one = 1  # one
    list = ["a", "b"]
    spaced = [ "a", "b" ]
    long = [
      "a",  # the first
      # about b
      "b"
    ]
    inline = { a = 1, b = 2 }
    tight = {a = 1}

    # About b.
    [b]
    two = 2

    # The end.
""")

JSON = _text("""
    {
      "title": "x",
      "a": {
        "one": 1,
        "list": ["a", "b"],
        "long": [
          "a",
          "b"
        ],
        "inline": { "a": 1, "b": 2 }
      },
      "none": {}
    }
""")

YAML = _text("""
    # The top.
    title: x  # the title

    # About a.
    a:
      one: 1  # one
      list: [a, b]
      long:
        - a  # the first
        # about b
        - b
      items:
        - name: x
          run: y

      inline: {a: 1, b: 2}

    # About b.
    b:
      two: 2

    # The end.
""")

AT_END = "def new(x):\n    # Inside.\n    return x\n"
TS_NEW = "// Above.\nfunction made() {\n  // Inside.\n  return 1;\n}"

ROUND_TRIPS: list[tuple[str, Operation]] = [
    *(
        (PY, op)
        for op in (
            ops.AddImport("m.py", "json"),
            ops.AddImport("m.py", "json as j"),
            ops.AddImport("m.py", "a.b.c"),
            ops.AddImport("m.py", "z", names=["y"]),
            ops.AddImport("m.py", "a", names=["z"]),
            ops.AddImport("m.py", "d", names=["f as g2"]),
            ops.InsertInto("m.py", Module(), AT_END),
            ops.InsertInto("m.py", Module(), AT_END, position="start"),
            ops.InsertInto("m.py", Module(), "x = 1"),
            ops.InsertInto("m.py", Module(), "# About it.\nx = 1\ny = 2", position="start"),
            ops.InsertInto("m.py", Class("A"), AT_END),
            ops.InsertInto("m.py", Class("A"), "y = 1"),
            ops.InsertInto("m.py", Class("A"), "y = 1", position="start"),
            ops.InsertInto("m.py", Class("A"), AT_END, position="start"),
            ops.InsertInto("m.py", Function("f", within=Class("A")), "a()", position="start"),
            ops.InsertInto("m.py", Function("f", within=Class("A")), "a()"),
            ops.InsertInto("m.py", Function("g"), "@d\nclass X:\n    pass"),
            ops.InsertInto("m.py", Variable("ITEMS"), "x = 1", position="after"),
            ops.InsertInto("m.py", Variable("ITEMS"), "x = 1", position="before"),
            ops.InsertInto("m.py", Statement("print(os, b, c, e)"), "p()", position="before"),
            ops.InsertInto("m.py", Statement("print(os, b, c, e)"), "p()", position="after"),
            ops.InsertInto("m.py", Function("g"), "@d\ndef h(): ...", position="before"),
            ops.InsertInto("m.py", Function("g"), "@d\ndef h(): ...", position="after"),
            ops.AppendToList("m.py", Variable("ITEMS"), "3"),
            ops.AppendToList("m.py", Variable("LONG"), '"c"'),
            ops.AppendToList("m.py", Variable("PAIR"), "2"),
            ops.AppendToList("m.py", Variable("NONE"), "f(1, 2)"),
            ops.AppendToList("m.py", Variable("LONG"), "(1, 'é')"),
            ops.ReplaceRegion("m.py", "r", "x = 1\n"),
            ops.ReplaceRegion("m.py", "r", "x = 1\n", position="start"),
        )
    ),
    *(
        (TS, op)
        for op in (
            ops.AddImport("m.ts", "./polyfills"),
            ops.AddImport("m.ts", "node:path as path"),
            ops.AddImport("m.ts", "z", names=["y"]),
            ops.AddImport("m.ts", "z", names=["type Y"]),
            ops.AddImport("m.ts", "z", names=["default as z"]),
            ops.AddImport("m.ts", "a", names=["n as m"]),
            ops.AddImport("m.ts", "b", names=["d as dd"]),
            ops.AddImport("m.ts", "b", names=["default as bb"]),
            ops.AddImport("m.ts", "t", names=["type U"]),
            ops.AddImport("m.ts", "d", names=["f"]),
            ops.InsertInto("m.ts", Module(), TS_NEW),
            ops.InsertInto("m.ts", Module(), TS_NEW, position="start"),
            ops.InsertInto("m.ts", Module(), "made();"),
            ops.InsertInto("m.ts", Module(), "made();\nmore();", position="start"),
            ops.InsertInto("m.ts", Class("A"), "h() {\n  return 2;\n}"),
            ops.InsertInto("m.ts", Class("A"), "y = 2;"),
            ops.InsertInto("m.ts", Class("A"), "y = 2;", position="start"),
            ops.InsertInto("m.ts", Class("A"), "@d()\nh() {}", position="start"),
            ops.InsertInto("m.ts", Function("f", within=Class("A")), "a();"),
            ops.InsertInto("m.ts", Function("f", within=Class("A")), "a();", position="start"),
            ops.InsertInto("m.ts", Function("g"), "a();"),
            ops.InsertInto("m.ts", Function("g"), TS_NEW, position="before"),
            ops.InsertInto("m.ts", Function("g"), TS_NEW, position="after"),
            ops.InsertInto("m.ts", Variable("items"), "const x = 1;", position="after"),
            ops.InsertInto("m.ts", Variable("items"), "const x = 1;", position="before"),
            ops.InsertInto("m.ts", Statement("g();"), "h();", position="before"),
            ops.AppendToList("m.ts", Variable("items"), "3"),
            ops.AppendToList("m.ts", Variable("long"), "{ a: 1, b: [2] }"),
            ops.AppendToList("m.ts", Variable("none"), "f(1, 2)"),
            ops.ReplaceRegion("m.ts", "r", "x();\n"),
        )
    ),
    *(
        (TOML, op)
        for op in (
            ops.SetKey("m.toml", "a.new", {"a": 1, "b": ["x"]}),
            ops.SetKey("m.toml", "a.new", "# not a comment\n# but text"),
            ops.SetKey("m.toml", "b.new", [1, 2]),
            ops.SetKey("m.toml", "a.inline.new", 1),
            ops.SetKey("m.toml", "a.tight.new", 1),
            ops.AppendToArray("m.toml", "a.list", "c"),
            ops.AppendToArray("m.toml", "a.spaced", "c"),
            ops.AppendToArray("m.toml", "a.long", "c"),
            ops.AppendToArray("m.toml", "a.long", {"a": 1}),
            ops.ReplaceRegion("m.toml", "r", "[r]\n"),
        )
    ),
    ("a = 1\n\n[b]\nc = 1\n", ops.SetKey("m.toml", "new", 1)),
    ("a = {}\n", ops.SetKey("m.toml", "a.new", 1)),
    ("a = [\n]\n", ops.AppendToArray("m.toml", "a", 1)),
    *(
        (JSON, op)
        for op in (
            ops.SetKey("m.json", "new", 1),
            ops.SetKey("m.json", "a.new", {"a": 1, "b": ["x"]}),
            ops.SetKey("m.json", "a.inline.new", [1]),
            ops.SetKey("m.json", "none.new", 1),
            ops.AppendToArray("m.json", "a.list", "c"),
            ops.AppendToArray("m.json", "a.long", {"a": 1}),
        )
    ),
    *(
        (YAML, op)
        for op in (
            ops.SetKey("m.yaml", "new", 1),
            ops.SetKey("m.yaml", "a.new", {"a": 1, "b": ["x"]}),
            ops.SetKey("m.yaml", "b.new", "# not a comment\n# but text\n"),
            ops.SetKey("m.yaml", "a.inline.new", 1),
            ops.AppendToArray("m.yaml", "a.list", "c"),
            ops.AppendToArray("m.yaml", "a.long", "c"),
            ops.AppendToArray("m.yaml", "a.items", {"name": "z", "run": "w"}),
            ops.ReplaceRegion("m.yaml", "r", "r: 1\n"),
        )
    ),
]


@pytest.mark.parametrize(("source", "op"), ROUND_TRIPS, ids=lambda x: str(x)[:120])
def test_removing_what_was_just_added_gives_the_file_as_it_was(source: str, op: Operation) -> None:
    after = _apply(source, op)
    assert after != source
    assert _remove(after, op) == source


def test_a_blank_line_that_may_be_someone_elses_stays() -> None:
    for path, text, code in (
        ("m.py", "a = 1\n\nb = 2\n", "def f():\n    pass"),
        ("m.ts", "let a = 1\n\nlet b = 2\n", "function f() {}"),
    ):
        op = ops.InsertInto(path, Variable("a"), code, position="after")
        assert _remove(_apply(text, op), op) == text
        # The same blank lines are there if there was none, so one stays.
        assert _remove(_apply(text.replace("\n\n", "\n"), op), op) == text


@pytest.mark.parametrize(
    ("before", "op", "after"),
    [
        # An import wherever it is, and with the comment at the end of its line.
        ("import a, json  # x\n", ops.AddImport("m.py", "json"), "import a  # x\n"),
        ("import json, a\n", ops.AddImport("m.py", "json"), "import a\n"),
        ("# x\nimport json  # y\nimport json\n", ops.AddImport("m.py", "json"), "# x\n"),
        (
            "from .a import (\n    b,\n    c\n)\n",
            ops.AddImport("m.py", ".a", names=["c"]),
            "from .a import (\n    b\n)\n",
        ),
        (
            "x = 'é'; y = 'json'\nfrom a import é, b\n",
            ops.AddImport("m.py", "a", names=["b"]),
            "x = 'é'; y = 'json'\nfrom a import é\n",
        ),
        ("\ufeffimport json\nx = 1\n", ops.AddImport("m.py", "json"), "\ufeffx = 1\n"),
        # The last statement of a body leaves a pass.
        (
            "def f():\n    g()  # x\n",
            ops.InsertInto("m.py", Function("f"), "g()"),
            "def f():\n    pass\n",
        ),
        # Formatted another way since.
        (
            "def f():\n    a()\n    g(\n        1,\n    )\n",
            ops.InsertInto("m.py", Function("f"), "g(1)"),
            "def f():\n    a()\n",
        ),
        ("X = [\n    1,  # one\n]\n", ops.AppendToList("m.py", Variable("X"), "1"), "X = [\n]\n"),
        ("X = [1, 2]\n", ops.AppendToList("m.py", Variable("X"), "1"), "X = [2]\n"),
        ("X = (1, 2)\n", ops.AppendToList("m.py", Variable("X"), "1"), "X = (2,)\n"),
        ("X = (1, 2)\n", ops.AppendToList("m.py", Variable("X"), "2"), "X = (1,)\n"),
        ("X = (2,)\n", ops.AppendToList("m.py", Variable("X"), "2"), "X = ()\n"),
        (
            'import A, { b } from "m";\n',
            ops.AddImport("m.ts", "m", names=["default as A"]),
            'import { b } from "m";\n',
        ),
        (
            'import { type b, c } from "m";\n',
            ops.AddImport("m.ts", "m", names=["type b"]),
            'import { c } from "m";\n',
        ),
        (
            "\ufefflet a = [1];\n",
            ops.AppendToList("m.ts", Variable("a"), "1"),
            "\ufefflet a = [];\n",
        ),
        (
            "function f() {\n  g();\n}\n",
            ops.InsertInto("m.ts", Function("f"), "g();"),
            "function f() {}\n",
        ),
        (
            "function f() {\n  // x\n  g();\n}\n",
            ops.InsertInto("m.ts", Function("f"), "g();"),
            "function f() {\n  // x\n}\n",
        ),
        ("[a]\nb = 1 # x\n# y\n\n[c]\n", ops.SetKey("m.toml", "a.b", 1), "[a]\n# y\n\n[c]\n"),
        ("a = { b = 1, c = 2 }\n", ops.SetKey("m.toml", "a.b", 1), "a = { c = 2 }\n"),
        ("a = { b = 1 }\n", ops.SetKey("m.toml", "a.b", 1), "a = {}\n"),
        ("[a.b]\nx = 1\n\n# c\n[c]\n", ops.SetKey("m.toml", "a.b", {"x": 1}), "# c\n[c]\n"),
        ("a = [1]\n", ops.AppendToArray("m.toml", "a", 1), "a = []\n"),
        ('{"a": [1]}', ops.AppendToArray("m.json", "a", 1), '{"a": []}'),
        ('{"a": 1, "b": 2}', ops.SetKey("m.json", "a", 1), '{"b": 2}'),
        ("a:\n  b: 1\nc: 2\n", ops.SetKey("m.yaml", "a.b", 1), "a: {}\nc: 2\n"),
        ("a: # x\n  - 1\n# y\n", ops.AppendToArray("m.yaml", "a", 1), "a: [] # x\n# y\n"),
        ("a: 1\n", ops.SetKey("m.yaml", "a", 1), ""),
        (
            "a:\n- b: 1\n  c: 2\n- d\n",
            ops.AppendToArray("m.yaml", "a", "d"),
            "a:\n- b: 1\n  c: 2\n",
        ),
        ("a: [1]\nb: {c: 1}\n", ops.SetKey("m.yaml", "b.c", 1), "a: [1]\nb: {}\n"),
    ],
)
def test_what_removing_leaves(before: str, op: Operation, after: str) -> None:
    assert _remove(before, op) == after


@pytest.mark.parametrize(
    ("source", "op", "reason"),
    [
        (
            "from __future__ import annotations\n",
            ops.AddImport("m.py", "__future__", names=["annotations"]),
            "m.py may rely on it",
        ),
        ("import json; x = 1\n", ops.AddImport("m.py", "json"), "it shares a line with other code"),
        ("x = 1; import json\n", ops.AddImport("m.py", "json"), "it shares a line with other code"),
        ("a(); b()\n", ops.InsertInto("m.py", Module(), "a()"), "it shares a line with other code"),
        (
            "class A: x = 1\n",
            ops.InsertInto("m.py", Class("A"), "x = 1"),
            "it shares a line with other code",
        ),
        (
            "def f():\n    # mine\n    return 1\n",
            ops.InsertInto("m.py", Module(), "def f():\n    return 1"),
            "it has comments that joinwright didn't write",
        ),
        (
            "X = [\n    1,\n    # x\n    2, 3]\n",
            ops.AppendToList("m.py", Variable("X"), "2"),
            "there's a comment next to it",
        ),
        (
            "a(); b();\n",
            ops.InsertInto("m.ts", Module(), "a();"),
            "it shares a line with other code",
        ),
        (
            "function f() {\n  // mine\n  g();\n}\n",
            ops.InsertInto("m.ts", Module(), "function f() {\n  g();\n}"),
            "it has comments that joinwright didn't write",
        ),
        (
            "[[a]]\nb = 1\n",
            ops.AppendToArray("m.toml", "a", {"b": 1}),
            "it's a table of its own, in an array of tables",
        ),
        (
            "a = [\n  1,\n  # mine\n  2,\n]\n",
            ops.SetKey("m.toml", "a", [1, 2]),
            "there are comments in it that joinwright didn't write",
        ),
        ("a: &x\n  b: 1\nc:\n  <<: *x\n", ops.SetKey("m.yaml", "c.b", 1), "it's merged in with <<"),
        (
            "a: &x 1\nb: *x\n",
            ops.SetKey("m.yaml", "a", 1),
            "joinwright can't remove it without changing something else",
        ),
        (
            '{"a": 1, "a": 2}',
            ops.SetKey("m.json", "a", 2),
            "joinwright can't remove it without changing something else",
        ),
    ],
)
def test_what_has_to_stay(source: str, op: Operation, reason: str) -> None:
    with pytest.raises(ConflictError) as info:
        _remove(source, op)
    assert str(info.value) == reason


def _still_uses(source: str, op: Operation) -> str | None:
    """What ``source``, which has ``op``, still uses of it once it's gone."""
    backend = BACKENDS[op.path[op.path.index(".") :]]
    name: str | None = backend.still_uses(_remove(source, op), op)  # type: ignore[attr-defined]
    return name


@pytest.mark.parametrize(
    "use",
    [
        "json.dumps(1)",
        "json = json or None",
        "__all__ = ['json']",
        "__all__ += ['json']",
        "x: 'json.X' = 1",
        "def f(x: 'list[json.X]'): ...",
        "def f() -> 'json.X': ...",
        "cast('json.X', 1)",
        "x = []  # type: list[json.X]",
        "def f():\n    global json",
        "Maybe = Optional['json']",
        "class Repo(Base['json']): ...",
        "Id = Annotated['json', 1]",
        "type X = 'json'",
        "def f[T: 'json'](): ...",
    ],
)
def test_what_uses_an_import(use: str) -> None:
    source = f"import json\n{use}\n"
    assert _still_uses(source, ops.AddImport("m.py", "json")) == "json"


def test_a_string_that_is_only_text_uses_nothing() -> None:
    source = "import os\nX = eval('os.getcwd()')\n"
    assert _still_uses(source, ops.AddImport("m.py", "os")) is None


@pytest.mark.parametrize(
    ("source", "module", "name"),
    [
        *(
            (f'import {{ a }} from "a";\n{use}\n', "a", "a")
            for use in ("a();", "let x: a;", "export { a };", "let x = { a };", "<a.B />;")
        ),
        ('import React from "react";\nlet x = <p />;\n', "react", "default as React"),
        ('// @jsx h\nimport { h } from "p";\n', "p", "h"),
    ],
)
def test_what_uses_a_typescript_import(source: str, module: str, name: str) -> None:
    op = ops.AddImport("m.tsx", module, names=[name])
    assert _still_uses(source, op) == name.removeprefix("default as ")


@pytest.mark.parametrize(
    ("op", "rest", "used"),
    [
        # Python: what a definition is, and what uses it.
        (ops.InsertInto("m.py", Module(), "x = f()"), "\n\n@x.y\ndef g(): ...\n", "x"),
        (ops.InsertInto("m.py", Module(), "x = f()"), "x += 1\n", "x"),
        (ops.InsertInto("m.py", Module(), "x = f()"), "x = 2\n", None),
        (ops.InsertInto("m.py", Module(), "x = f()"), "y.x\n", None),
        (ops.InsertInto("m.py", Module(), "x: int = 1"), "print(x)\n", "x"),
        (ops.InsertInto("m.py", Module(), "a, x = f()"), "print(x)\n", "x"),
        (ops.InsertInto("m.py", Module(), "type X = int"), "y: X\n", "X"),
        (ops.InsertInto("m.py", Module(), "x = f(x)"), "print(x)\n", None),
        (ops.InsertInto("m.py", Module(), "x.y = 1"), "print(x)\n", None),
        (ops.InsertInto("m.py", Module(), "def x():\n    return x()"), "y = 1\n", None),
        (ops.InsertInto("m.py", Module(), "def x():\n    return x()"), "x()\n", "x"),
        (ops.InsertInto("m.py", Module(), "class X: ..."), "def f(a: 'X'): ...\n", "X"),
        (
            ops.InsertInto("m.py", Module(), "try:\n    import x\nexcept E:\n    x = None"),
            "print(x)\n",
            "x",
        ),
        (ops.InsertInto("m.py", Module(), "f(x)"), "print(x)\n", None),
        (ops.AppendToList("m.py", Variable("L"), "x"), "L = [1]\nprint(x)\n", None),
        # In a function, only that function; in a class, what's done with its members.
        (ops.InsertInto("m.py", Function("g"), "x = 1"), "def g():\n    z()\nx\n", None),
        (
            ops.InsertInto("m.py", Function("g"), "x = 1", position="start"),
            "def g():\n    return x\n",
            "x",
        ),
        (
            ops.InsertInto("m.py", Class("A"), "def x(self): ..."),
            "class A:\n    def f(self, x):\n        return x\n",
            None,
        ),
        (
            ops.InsertInto("m.py", Class("A"), "def x(self): ..."),
            "class A:\n    def f(self):\n        return self.x()\n",
            "x",
        ),
        (
            ops.InsertInto("m.py", Function("f", within=Class("A")), "x = 1", position="before"),
            "class A:\n    y = x\n\n    def f(self): ...\n",
            "x",
        ),
        (
            ops.InsertInto("m.py", Class("A"), "def __init__(self): ..."),
            "class A:\n    y = 1\n\n\nclass B(A):\n    def f(self):\n        super().__init__()\n",
            None,
        ),
        # TypeScript.
        (ops.InsertInto("m.ts", Module(), "const x = f();"), "g(x);\n", "x"),
        (ops.InsertInto("m.py", Module(), "for i in f(): x = i"), "g(i)\n", "i"),
        (ops.InsertInto("m.py", Module(), "for i in f(): x = i"), "g(x)\n", "x"),
        (ops.InsertInto("m.py", Module(), "with f() as (a, b), c: ..."), "g(b)\n", "b"),
        (ops.InsertInto("m.py", Module(), "while f(): x = 1"), "g(c)\n", None),
        (ops.InsertInto("m.ts", Module(), "const x = f();"), "y.x;\n", None),
        (ops.InsertInto("m.ts", Module(), "const x = f();"), "function g(x: A) {}\n", None),
        (ops.InsertInto("m.ts", Module(), "const x = f();"), "function g() { let x; }\n", None),
        (ops.InsertInto("m.ts", Module(), "export function x() { x(); }"), "x();\n", "x"),
        (ops.InsertInto("m.ts", Module(), "function x() { x(); }"), "y();\n", None),
        (ops.InsertInto("m.ts", Module(), "class X {}"), "let y: X;\n", "X"),
        (ops.InsertInto("m.ts", Module(), "f(x);"), "g(x);\n", None),
        (ops.AppendToList("m.ts", Variable("l"), "x"), "const l = [1];\ng(x);\n", None),
        (
            ops.InsertInto("m.ts", Function("g"), "const x = 1;"),
            "function g() {\n  y();\n}\ng(x);\n",
            None,
        ),
        (
            ops.InsertInto("m.ts", Class("A"), "x() {}"),
            "class A {\n  f() {\n    this.x();\n  }\n}\n",
            "x",
        ),
        (ops.InsertInto("m.ts", Class("A"), "x() {}"), "class A {\n  y = { x: 1 };\n}\n", None),
    ],
)
def test_what_uses_a_definition(op: Operation, rest: str, used: str | None) -> None:
    backend = BACKENDS[op.path[op.path.index(".") :]]
    assert backend.still_uses(rest, op) == used  # type: ignore[attr-defined]


@pytest.mark.parametrize("path", ["m.py", "m.ts"])
def test_a_definition_in_something_that_is_gone_is_not_used(path: str) -> None:
    code = "x = 1" if path == "m.py" else "let x = 1;"
    op = ops.InsertInto(path, Function("f"), code)
    backend = BACKENDS[op.path[op.path.index(".") :]]
    assert backend.still_uses("x\n", op) is None  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("source", "op", "after"),
    [
        # A comment that came with the code goes with it, unless it was changed.
        ("# x\nf()\n", ops.InsertInto("m.py", Module(), "# x\nf()"), ""),
        ("# mine\nf()\n", ops.InsertInto("m.py", Module(), "# x\nf()"), "# mine\n"),
        ("// mine\nf();\n", ops.InsertInto("m.ts", Module(), "// x\nf();"), "// mine\n"),
        ("a = [1]; X = [1]\n", ops.AppendToList("m.py", Variable("X"), "1"), "a = [1]; X = []\n"),
        (
            "é = [1]; X = [(1, 2), 3]\n",
            ops.AppendToList("m.py", Variable("X"), "(1, 2)"),
            "é = [1]; X = [3]\n",
        ),
        # Over several lines.
        (
            "X = (\n    1,\n    2,\n)\n",
            ops.AppendToList("m.py", Variable("X"), "2"),
            "X = (\n    1,\n)\n",
        ),
        ("a: {\n  b: 1,\n  c: 2\n}\n", ops.SetKey("m.yaml", "a.c", 2), "a: {b: 1}\n"),
    ],
)
def test_comments_and_lines(source: str, op: Operation, after: str) -> None:
    try:
        assert _remove(source, op) == after
    except ConflictError as exc:  # YAML that ruamel.yaml would lay out differently
        assert op.path == "m.yaml", exc


@pytest.mark.parametrize(
    ("source", "op"),
    [
        ("X = 1, \\\n    2\n", ops.AppendToList("m.py", Variable("X"), "2")),
        ("let x = y\nz;\n(c)\n", ops.InsertInto("m.ts", Module(), "z;")),
    ],
)
def test_what_cant_be_cut_out(source: str, op: Operation) -> None:
    with pytest.raises(ConflictError, match="can't remove it without changing the code around it"):
        _remove(source, op)


def test_a_key_used_elsewhere_in_yaml_stays() -> None:
    with pytest.raises(ConflictError, match="without changing something else"):
        _remove("a: &x\n  b: 1\nc: *x\n", ops.SetKey("m.yaml", "a.b", 1), there=False)


def test_the_blank_line_after_a_mapping_with_a_merge_stays() -> None:
    for start in ("  <<: *b\n", "  # c\n  <<:\n    - *b\n"):
        source = f"b: &b\n  k: 1\nx:\n{start}\n# about y\ny: 1\n"
        op = ops.SetKey("m.yaml", "x.v", 3)
        assert _remove(_apply(source, op), op) == source
    source = "b: &b\n  k: 1\nx:\n  <<: *b\n  # c\n  v: 3\n\ny: 1\n"
    assert _remove(source, ops.SetKey("m.yaml", "x.v", 3)) == source.replace("  v: 3\n", "")
    # One that comes later is no reason to keep a blank line above it.
    source = "b: &b\n  k: 1\nx:\n  v: 3\n\n  <<: *b\n"
    assert _remove(source, ops.SetKey("m.yaml", "x.v", 3)) == source.replace("  v: 3\n\n", "")


@pytest.mark.parametrize("path", ["m.py", "m.ts"])
@pytest.mark.parametrize("code", ["go()", "def f(): ..."])
def test_blank_lines_at_the_end_of_a_file_stay(path: str, code: str) -> None:
    if path == "m.ts":
        code = code.replace("def f(): ...", "function f() {}")
    source, op = "app = 1\n\n\n\n", ops.InsertInto(path, Module(), code)
    assert _remove(_apply(source, op), op) == source


def test_an_anchor_that_loses_its_last_use_stays() -> None:
    source = "a: &x\n  b: 1\nc: *x\nd: &y 2\ne: *y\n"
    for keys, value in (("c", {"b": 1}), ("e", 2)):
        op = ops.SetKey("m.yaml", keys, value)
        line = "c: *x\n" if keys == "c" else "e: *y\n"
        assert _remove(source, op) == source.replace(line, "")
    for flow in ("{d: *x}", "[*x]"):
        source = f"a: &x\n  b: 1\nc: {flow}\n"
        replaced = ops.SetKey("m.yaml", "c", 3, replace=True)
        assert _apply(source, replaced) == source.replace(flow, "3")
