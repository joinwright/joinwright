"""Edits never land in a marked region they aren't aimed at (ADR-0021)."""

from pathlib import Path

import pytest

from joinwright import Operation, Plan, generator, ops
from joinwright.anchors import Class, Function, Module, Statement, Variable
from joinwright.backends._base import default_registry
from joinwright.errors import PlanError
from joinwright.testing import Project


def _apply(source: str, *plan_ops: Operation) -> str:
    registry = default_registry()
    for op in plan_ops:
        source = registry.backend_for(op).apply(source, op)
    return source


def _generator(name: str, *plan_ops: Operation):  # type: ignore[no-untyped-def]
    return generator(name)(lambda opts, ctx: Plan(plan_ops))


def _region(path: str, content: str, position: str = "end") -> ops.ReplaceRegion:
    return ops.ReplaceRegion(path, "r", content, position=position)  # type: ignore[arg-type]


PY, TS = "a.py", "a.ts"
G = ops.InsertInto(PY, Module(), "def g():\n    pass")
G_TS = ops.InsertInto(TS, Module(), "function g() {}")


@pytest.mark.parametrize(
    ("region", "edit"),
    [
        (_region(PY, "A = 1\n"), G),
        (_region(PY, "A = 1\n", "start"), ops.AddImport(PY, "os")),
        (_region(PY, "import a\nA = 1\n", "start"), ops.AddImport(PY, "os")),
        (
            _region(PY, "import a\nA = 1\n", "start"),
            ops.InsertInto(PY, Module(), "s()", position="start"),
        ),
        (_region(TS, "a();\n"), G_TS),
        (_region(TS, "a();\n", "start"), ops.AddImport(TS, "./m", ["b"])),
        (_region(TS, "import a from 'a';\na();\n", "start"), ops.AddImport(TS, "./m", ["b"])),
        (
            _region(TS, "import a from 'a';\na();\n", "start"),
            ops.InsertInto(TS, Module(), "s();", position="start"),
        ),
    ],
)
def test_both_orders_are_idempotent(
    tmp_path: Path, region: ops.ReplaceRegion, edit: Operation
) -> None:
    for number, plan_ops in enumerate(([region, edit], [edit, region])):
        root = tmp_path / str(number)
        root.mkdir()
        project = Project(root, {PY: "X = 1\n", TS: "x();\n"})
        project.assert_idempotent(_generator("g", *plan_ops))
        text = project.read(edit.path)
        assert text is not None
        assert f"BEGIN joinwright:r\n{region.content}" in text
        assert region.content + ("# END" if edit.path == PY else "// END") in text


@pytest.mark.parametrize(
    ("path", "content", "edit", "added"),
    [
        (PY, "A = 1\n", G, "def g():"),
        (TS, "a();\n", G_TS, "function g() {}"),
    ],
)
def test_two_generators_keep_each_others_code(
    tmp_path: Path, path: str, content: str, edit: Operation, added: str
) -> None:
    project = Project(tmp_path, {PY: "X = 1\n", TS: "x();\n"})
    a, b = _generator("a", _region(path, content)), _generator("b", edit)
    project.run(a)
    project.run(b)
    project.assert_idempotent(a)
    project.assert_idempotent(b)
    project.run(_generator("a", _region(path, content.replace("1", "2") + "\n")))
    text = project.read(path)
    assert text is not None
    assert added in text


def _python_region(content: str) -> str:
    return f"# BEGIN joinwright:r\n{content}# END joinwright:r\n"


def _typescript_region(content: str) -> str:
    return f"// BEGIN joinwright:r\n{content}// END joinwright:r\n"


@pytest.mark.parametrize(
    ("content", "op", "above", "below"),
    [
        # Below a docstring, imports, or __future__ imports; above other code.
        ('"""Doc."""\n', ops.AddImport(PY, "os"), "", "import os\n"),
        ("import a\n", ops.AddImport(PY, "os"), "", "import os\n"),
        ("from __future__ import annotations\nA = 1\n", ops.AddImport(PY, "os"), "", "import os\n"),
        ("A = 1\n", ops.AddImport(PY, "os"), "import os\n", ""),
        (
            '"""Doc."""\n',
            ops.AddImport(PY, "__future__", ["annotations"]),
            "",
            "from __future__ import annotations\n",
        ),
        # Names that the region imports are there already; it isn't given more.
        (
            "from m import a\nA = 1\n",
            ops.AddImport(PY, "m", ["a", "b"]),
            "from m import b\n",
            "",
        ),
    ],
)
def test_where_it_goes_in_python(content: str, op: Operation, above: str, below: str) -> None:
    region = _python_region(content)
    result = _apply(region + "\nX = 1\n", op)
    before, found, after = result.partition(region)
    assert found
    assert before.strip() == above.strip()
    assert after.strip() == (below + "\nX = 1").strip()
    assert _apply(result, op) == result


@pytest.mark.parametrize(
    ("content", "op", "above", "below"),
    [
        ("'use client'\n", ops.AddImport(TS, "m", ["b"]), "", "import { b } from 'm'\n"),
        ("import a from 'a'\n", ops.AddImport(TS, "m", ["b"]), "", "import { b } from 'm'\n"),
        (
            "import { a } from 'm'\na()\n",
            ops.AddImport(TS, "m", ["a", "b"]),
            "import { b } from",
            "",
        ),
        # Without semicolons, these would be read as more of the statement above.
        ("a()\n", ops.InsertInto(TS, Module(), "(b)()", position="start"), "(b)()", ""),
        ("(a)()\n", ops.InsertInto(TS, Module(), "b()", position="start"), "b();", ""),
    ],
)
def test_where_it_goes_in_typescript(content: str, op: Operation, above: str, below: str) -> None:
    region = _typescript_region(content)
    result = _apply(region + "\nx()\n", op)
    before, found, after = result.partition(region)
    assert found
    assert before.strip().startswith(above.strip())
    assert bool(before.strip()) == bool(above)
    assert after.strip().startswith((below or "x()").strip())
    assert _apply(result, op) == result


def test_a_semicolon_sets_the_code_apart_from_the_region() -> None:
    region = _typescript_region("a()\n")
    op = ops.InsertInto(TS, Module(), "(b)()")
    assert _apply(f"x()\n\n{region}", op) == f"x()\n\n{region}\n;(b)()\n"


@pytest.mark.parametrize(
    ("source", "op", "expected"),
    [
        (
            "class A:\n    # BEGIN joinwright:r\n    x = 1\n    # END joinwright:r\n",
            ops.InsertInto(PY, Class("A"), "y = 2"),
            "class A:\n    # BEGIN joinwright:r\n    x = 1\n    # END joinwright:r\n    y = 2\n",
        ),
        (
            "def f():\n    # BEGIN joinwright:r\n    pass\n    # END joinwright:r\n",
            ops.InsertInto(PY, Function("f"), "y()"),
            "def f():\n    # BEGIN joinwright:r\n    pass\n    # END joinwright:r\n    y()\n",
        ),
        (
            "L = [\n    # BEGIN joinwright:r\n    1,\n    # END joinwright:r\n]\n",
            ops.AppendToList(PY, Variable("L"), "2"),
            "L = [\n    # BEGIN joinwright:r\n    1,\n    # END joinwright:r\n    2,\n]\n",
        ),
        (
            "class A {\n  // BEGIN joinwright:r\n  x = 1;\n  // END joinwright:r\n}\n",
            ops.InsertInto(TS, Class("A"), "y = 2;"),
            "class A {\n  // BEGIN joinwright:r\n  x = 1;\n  // END joinwright:r\n\n  y = 2;\n}\n",
        ),
        (
            "from m import (\n    # BEGIN joinwright:r\n    a as b,\n    # END joinwright:r\n)\n",
            ops.AddImport(PY, "m", ["c"]),
            "from m import (\n    # BEGIN joinwright:r\n    a as b,\n    # END joinwright:r\n"
            "    c,\n)\n",
        ),
        (
            "const l = [\n  // BEGIN joinwright:r\n  1,\n  // END joinwright:r\n];\n",
            ops.AppendToList(TS, Variable("l"), "2"),
            "const l = [\n  // BEGIN joinwright:r\n  1,\n  // END joinwright:r\n  2\n];\n",
        ),
        (  # the last item needs a comma, so the region has to change
            "from m import (\n    # BEGIN joinwright:r\n    a as b\n    # END joinwright:r\n)\n",
            ops.AddImport(PY, "m", ["c"]),
            "from m import (\n    # BEGIN joinwright:r\n    a as b,\n    # END joinwright:r\n"
            "    c\n)\n",
        ),
        (  # past the code in the first region, it would land in the next
            "# BEGIN joinwright:r\nimport a\nA = 1\n# END joinwright:r\n"
            "# BEGIN joinwright:s\nimport b\nB = 1\n# END joinwright:s\n",
            ops.InsertInto(PY, Module(), "c()", position="start"),
            "# BEGIN joinwright:r\nimport a\nA = 1\n# END joinwright:r\n"
            "# BEGIN joinwright:s\nimport b\nB = 1\n# END joinwright:s\nc()\n",
        ),
        (  # past the first region, it would land in the next
            "# BEGIN joinwright:r\nimport a\n# END joinwright:r\n"
            "# BEGIN joinwright:s\nimport b\n# END joinwright:s\n",
            ops.AddImport(PY, "os"),
            "# BEGIN joinwright:r\nimport a\n# END joinwright:r\n"
            "# BEGIN joinwright:s\nimport b\n# END joinwright:s\nimport os\n",
        ),
        (  # a byte order mark stays first
            "\ufeff# BEGIN joinwright:r\nA = 1\n# END joinwright:r\n",
            ops.AddImport(PY, "os"),
            "\ufeffimport os\n\n# BEGIN joinwright:r\nA = 1\n# END joinwright:r\n",
        ),
        (  # no newline at the end of the file
            "# BEGIN joinwright:r\nA = 1\n# END joinwright:r",
            ops.InsertInto(PY, Module(), "b()"),
            "# BEGIN joinwright:r\nA = 1\n# END joinwright:r\nb()",
        ),
    ],
)
def test_regions_inside_other_code(source: str, op: Operation, expected: str) -> None:
    assert _apply(source, op) == expected
    assert _apply(expected, op) == expected


@pytest.mark.parametrize(
    ("content", "op", "expected"),
    [
        (
            "def f():\n    a()\n",
            ops.InsertInto(PY, Function("f"), "b()"),
            "def f():\n    a()\n    b()\n",
        ),
        (
            "a()\nc()\n",
            ops.InsertInto(PY, Statement("a()"), "b()", position="after"),
            "a()\nb()\nc()\n",
        ),
        (
            "def f():\n    a()\n",
            ops.InsertInto(PY, Module(), "def f():\n    b()", replace=True),
            "def f():\n    b()\n",
        ),
        (  # it has to go between the two
            '"""Doc."""\nA = 1\n',
            ops.AddImport(PY, "__future__", ["annotations"]),
            '"""Doc."""\nfrom __future__ import annotations\n\nA = 1\n',
        ),
    ],
)
def test_edits_aimed_inside_a_region_stay_there(content: str, op: Operation, expected: str) -> None:
    assert _apply(_python_region(content), op) == _python_region(expected)


def test_a_region_around_half_a_statement_is_left_as_it_is() -> None:
    source = "if x:\n    # BEGIN joinwright:r\n    a()\nelse:\n    b()\n    # END joinwright:r\n"
    op = ops.InsertInto(PY, Module(), "c()")
    assert _apply(source, op).count("c()") == 1


def test_replacing_a_definition_outside_changes_nothing_else() -> None:
    region = _python_region("A = 1\n")
    op = ops.InsertInto(PY, Module(), "def f():\n    b()", replace=True)
    result = _apply(f"X = 1\n\n{region}", op)
    assert region in result
    assert result.endswith("\ndef f():\n    b()\n")


@pytest.mark.parametrize(
    ("source", "op", "expected"),
    [
        (
            "[tool.x]\na = 1\n\n# BEGIN joinwright:r\n[tool.r]\nk = 1\n# END joinwright:r\n",
            ops.SetKey("p.toml", "tool.x.b", 1),
            "[tool.x]\na = 1\n\nb = 1\n# BEGIN joinwright:r\n[tool.r]\nk = 1\n# END joinwright:r\n",
        ),
        (
            "a:\n  - 1\n# BEGIN joinwright:r\n  - 5\n# END joinwright:r\n",
            ops.AppendToArray("p.yaml", "a", 2),
            "a:\n  - 1\n# BEGIN joinwright:r\n  - 5\n# END joinwright:r\n  - 2\n",
        ),
        (  # no newline at the end of the file
            "a:\n  - 1\n# BEGIN joinwright:r\n  - 5\n# END joinwright:r",
            ops.AppendToArray("p.yaml", "a", 2),
            "a:\n  - 1\n# BEGIN joinwright:r\n  - 5\n# END joinwright:r\n  - 2",
        ),
        (  # the region goes with the table it's in
            "[tool.x]\n# BEGIN joinwright:r\na = 1\n# END joinwright:r\n",
            ops.SetKey("p.toml", "tool.x", {"b": 1}, replace=True),
            "[tool]\nx = {b = 1}\n",
        ),
        (  # a value in the region is what the edit changes
            "# BEGIN joinwright:r\nk = 1\nm = 1\n# END joinwright:r\n",
            ops.SetKey("p.toml", "k", 2, replace=True),
            "# BEGIN joinwright:r\nk = 2\nm = 1\n# END joinwright:r\n",
        ),
    ],
)
def test_config_files(source: str, op: Operation, expected: str) -> None:
    assert _apply(source, op) == expected


def test_markers_moved_by_hand_are_where_to_look(tmp_path: Path) -> None:
    project = Project(tmp_path, {PY: "X = 1\n"})
    gen = _generator("g", G, _region(PY, "A = 1\n"))
    project.run(gen)
    (tmp_path / PY).write_text("X = 1\n" + _python_region("def g():\n    pass\nA = 1\n"))
    with pytest.raises(PlanError, match=r"the plan changes its own edit") as exc_info:
        project.run(gen, on_hand_edit="overwrite")
    assert exc_info.value.hint == (
        "If code or markers in a.py were moved by hand, put them back and run again. Otherwise,"
        " in the generator, make it one operation: give InsertInto the finished code or value."
    )
