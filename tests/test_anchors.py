"""Anchors and the shared code operations (InsertInto, AppendToList) as data."""

from collections.abc import Callable

import pytest

from joinwright import anchors, ops
from joinwright.anchors import Class, Function, Module, Statement, Variable
from joinwright.errors import PlanError


def test_describe() -> None:
    assert Module().describe() == "the module"
    assert Class("Settings").describe() == "class 'Settings'"
    assert Class("Settings").function("load").describe() == "function 'load' in class 'Settings'"
    assert Class("A").nested_class("B").variable("x").describe() == (
        "variable 'x' in class 'B' in class 'A'"
    )
    assert Function("f", within=Function("outer")).describe() == (
        "function 'f' in function 'outer'"
    )
    assert Statement("app = FastAPI()").describe() == "statement 'app = FastAPI()'"
    long = "x = " + "a" * 80
    assert Statement(long).describe() == f"statement {long[:57] + '...'!r}"
    assert Statement("if x:\n    y()").describe() == "statement 'if x:...'"


def test_anchors_are_values() -> None:
    assert Class("A").function("b") == Function("b", within=Class("A"))
    assert hash(Variable("x")) == hash(Variable("x"))
    assert anchors.Module() == Module()


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda: Class(""), r"Class: name must be a non-empty str without spaces, not ''"),
        (lambda: Function("a b"), r"Function: name must be .*, not 'a b'"),
        (lambda: Variable(3), r"Variable: name must be .*, not 3"),  # type: ignore[arg-type]
        (lambda: Statement("  \n"), r"Statement: code must be a non-empty str"),
        (
            lambda: Class("A", within=Variable("x")),  # type: ignore[arg-type]
            r"Class: within must be a Class, a Function",
        ),
        (lambda: Statement("x", within=Module()), r"Statement: within must be"),  # type: ignore[arg-type]
    ],
)
def test_invalid_anchors(make: object, message: str) -> None:
    with pytest.raises(PlanError, match=message):
        make()  # type: ignore[operator]


def test_insert_into_defaults_and_paths() -> None:
    op = ops.InsertInto("./app//main.py", Module(), "x = 1")
    assert (op.path, op.position) == ("app/main.py", "end")


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (
            lambda: ops.InsertInto("m.py", "Module", "x"),  # type: ignore[arg-type]
            r"^InsertInto 'm.py': anchor must be an Anchor, not 'Module'$",
        ),
        (lambda: ops.InsertInto("m.py", Module(), " "), r"code must be a non-empty str"),
        (
            lambda: ops.InsertInto("m.py", Module(), "x", position="middle"),  # type: ignore[arg-type]
            r"position must be 'start', 'end', 'before' or 'after', not 'middle'",
        ),
        (
            lambda: ops.InsertInto("m.py", Variable("x"), "y", position="end"),
            r"position 'end' needs a Module, Class or Function anchor, whose body the code"
            r" goes into; use 'before' or 'after' with Variable",
        ),
        (
            lambda: ops.InsertInto("m.py", Module(), "y", position="after"),
            r"there's nothing after the module; use position 'start' or 'end'",
        ),
        (
            lambda: ops.AppendToList("m.py", Class("A"), "x"),  # type: ignore[arg-type]
            r"^AppendToList 'm.py': anchor must be a Variable, not Class",
        ),
        (lambda: ops.AppendToList("m.py", Variable("A"), ""), r"value must be a non-empty str"),
    ],
)
def test_invalid_ops(make: object, message: str) -> None:
    with pytest.raises(PlanError, match=message):
        make()  # type: ignore[operator]


@pytest.mark.parametrize(
    ("make", "hint"),
    [
        (
            lambda: ops.InsertInto("m.py", Module, "x"),  # type: ignore[arg-type]
            'Create one from the class, e.g. Module() or Function("main").',
        ),
        (
            lambda: ops.AppendToList("m.py", "X", "1"),  # type: ignore[arg-type]
            'Use one from joinwright.anchors, e.g. Variable("ROUTERS").',
        ),
    ],
)
def test_hints_for_anchors(make: Callable[[], object], hint: str) -> None:
    with pytest.raises(PlanError) as exc_info:
        make()
    assert exc_info.value.hint == hint
