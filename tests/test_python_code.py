"""InsertInto and AppendToList in the Python backend, and what anchors mean there."""

import ast
import difflib
import textwrap
from dataclasses import dataclass

import pytest
from hypothesis import given
from hypothesis import strategies as st

from joinwright import ops
from joinwright._plan import Operation
from joinwright.anchors import Anchor, Class, Function, Module, Statement, Variable
from joinwright.backends._python_cst import PythonBackend
from joinwright.errors import (
    AmbiguousAnchorError,
    AnchorError,
    AnchorNotFoundError,
    ConflictError,
    PlanError,
)

backend = PythonBackend()


def _apply(source: str, op: Operation) -> str:
    """Apply ``op``, check the result parses, and that applying it again changes nothing."""
    result = backend.apply(textwrap.dedent(source), op)
    compile(result, op.path, "exec")
    assert backend.apply(result, op) == result, f"not idempotent: {op}"
    return result


def _insert(anchor: Anchor, code: str, position: ops.Position = "end") -> ops.InsertInto:
    return ops.InsertInto("app/main.py", anchor, textwrap.dedent(code), position=position)


def _append(anchor: Variable, value: str) -> ops.AppendToList:
    return ops.AppendToList("app/main.py", anchor, value)


MAIN = '''\
"""The app."""

from fastapi import FastAPI

from app.routes import health

ROUTERS = [
    health.router,  # always on
]

app = FastAPI()  # the app
app.include_router(health.router)


@dataclass
class Settings:
    """Settings."""

    debug: bool = False

    class Database:
        url = "sqlite://"

    async def load(self) -> None:
        pass


def create_app():
    """Make the app."""
    return app
'''

INSERT = [
    pytest.param(
        _insert(Module(), "app.include_router(invoices.router)"),
        """\
        @@
             return app
        +
        +
        +app.include_router(invoices.router)
        """,
        id="module end, after a def",
    ),
    pytest.param(
        _insert(Module(), "LOG = 'info'", "start"),
        """\
        @@

        +LOG = 'info'
         ROUTERS = [
        """,
        id="module start is after the imports",
    ),
    pytest.param(
        _insert(Statement("app=FastAPI( )"), "app.add_middleware(Timing)", "after"),
        """\
        @@
         app = FastAPI()  # the app
        +app.add_middleware(Timing)
         app.include_router(health.router)
        """,
        id="after a statement, compared by meaning",
    ),
    pytest.param(
        _insert(Statement("app = FastAPI()"), "# Time requests.\nTIMING = True", "before"),
        """\
        @@

        +# Time requests.
        +TIMING = True
         app = FastAPI()  # the app
        """,
        id="before a statement, with a comment",
    ),
    pytest.param(
        _insert(Function("create_app"), "def helper():\n    pass", "before"),
        """\
        @@

        +def helper():
        +    pass
        +
        +
         def create_app():
        """,
        id="before a def, two blank lines",
    ),
    pytest.param(
        _insert(Class("Settings"), "def save(self) -> None:\n    pass"),
        """\
        @@

        +    def save(self) -> None:
        +        pass
        +

        """,
        id="class end, a method, one blank line",
    ),
    pytest.param(
        _insert(Class("Settings"), "host: str = 'localhost'", "start"),
        """\
        @@

        +    host: str = 'localhost'
             debug: bool = False
        """,
        id="class start is after the docstring",
    ),
    pytest.param(
        _insert(Class("Settings").function("load"), "self.debug = True"),
        """\
        @@
             async def load(self) -> None:
        -        pass
        +        self.debug = True

        """,
        id="a body of only pass is replaced",
    ),
    pytest.param(
        _insert(Function("create_app"), "app.ready = True", "start"),
        """\
        @@
             \"\"\"Make the app.\"\"\"
        +    app.ready = True
             return app
        """,
        id="function start is after the docstring",
    ),
    pytest.param(
        _insert(Class("Settings").nested_class("Database"), "pool = 5"),
        """\
        @@
                 url = "sqlite://"
        +        pool = 5

        """,
        id="nested class",
    ),
    pytest.param(
        _insert(
            Statement("return app", within=Function("create_app")), "app.ready = True", "before"
        ),
        """\
        @@
             \"\"\"Make the app.\"\"\"
        +    app.ready = True
             return app
        """,
        id="statement within a function",
    ),
    pytest.param(
        _insert(Variable("debug", within=Class("Settings")), "verbose: bool = False", "after"),
        """\
        @@
             debug: bool = False
        +    verbose: bool = False

        """,
        id="after an annotated class variable",
    ),
    pytest.param(
        _insert(Module(), "if DEBUG:\n    app.debug = True"),
        """\
        @@
             return app
        +
        +
        +if DEBUG:
        +    app.debug = True
        """,
        id="compound statement",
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


ALREADY_THERE = [
    _insert(Module(), "app.include_router( health.router )"),
    _insert(Module(), "ROUTERS = [health.router]"),
    _insert(Class("Settings"), "debug: bool = False", "start"),
    _insert(Module(), "app = FastAPI()\napp.include_router(health.router)"),
    _insert(Statement("ROUTERS = [health.router]"), "app = FastAPI()", "after"),
    _insert(Function("create_app"), "return app  # moved, but still there", "start"),
]


@pytest.mark.parametrize("op", ALREADY_THERE, ids=[op.code for op in ALREADY_THERE])
def test_code_already_in_the_body_is_a_no_op(op: ops.InsertInto) -> None:
    assert backend.apply(MAIN, op) == MAIN


def test_a_different_definition_with_the_same_name_is_a_conflict() -> None:
    op = _insert(Module(), "def create_app():\n    return FastAPI()")
    with pytest.raises(ConflictError) as exc_info:
        backend.apply(MAIN, op)
    assert str(exc_info.value) == (
        "InsertInto 'app/main.py': the module already defines 'create_app', differently from"
        " the code to insert, and joinwright won't add a second definition."
    )
    assert exc_info.value.hint == (
        "Rename or remove the existing 'create_app' in app/main.py and run again."
    )
    with pytest.raises(ConflictError, match=r"class 'Settings' already defines 'Database'"):
        backend.apply(MAIN, _insert(Class("Settings"), "class Database:\n    pass"))


def test_the_same_definition_is_a_no_op() -> None:
    code = 'def create_app():\n    """Make the app."""\n    return app'
    assert backend.apply(MAIN, _insert(Module(), code)) == MAIN


@pytest.mark.parametrize(
    ("before", "op", "after"),
    [
        ("", _insert(Module(), "x = 1"), "x = 1\n"),
        ("x = 1", _insert(Module(), "y = 2"), "x = 1\ny = 2"),
        ("class A: pass\n", _insert(Class("A"), "x = 1"), "class A:\n    x = 1\n"),
        (
            "class A: x = 1  # one line\n",
            _insert(Class("A"), "y = 2"),
            "class A:  # one line\n    x = 1\n    y = 2\n",
        ),
        (
            "def f():\n  if x:\n    pass\n",
            _insert(Function("f"), "for i in y:\n    print(i)"),
            "def f():\n  if x:\n    pass\n  for i in y:\n    print(i)\n",
        ),
        ('"""Doc."""\n', _insert(Module(), "x = 1", "start"), '"""Doc."""\nx = 1\n'),
        (
            "a = 1; b = 2\nc = 3\n",
            _insert(Statement("b = 2"), "d = 4", "after"),
            "a = 1; b = 2\nd = 4\nc = 3\n",
        ),
        (
            "class P(Protocol):\n    ...\n",
            _insert(Class("P"), "def g(self) -> int: ..."),
            "class P(Protocol):\n    def g(self) -> int: ...\n",
        ),
        (
            "def outer():\n    def inner():\n        pass\n",
            _insert(Function("inner", within=Function("outer")), "return 1"),
            "def outer():\n    def inner():\n        return 1\n",
        ),
    ],
    ids=[
        "empty file",
        "no trailing newline kept",
        "one-line class body",
        "one-line body with a comment",
        "the file's own indentation",
        "start of a module with only a docstring",
        "a statement on a line with others",
        "a body of only ... is replaced",
        "nested function",
    ],
)
def test_insert_into_layouts(before: str, op: ops.InsertInto, after: str) -> None:
    assert _apply(before, op) == after


# --- AppendToList ----------------------------------------------------------------------

APPEND = [
    ("X = []", "'c'", "X = ['c']"),
    ("X = ()", "'c'", "X = ('c',)"),
    ("X = (a,)", "'c'", "X = (a, 'c')"),
    ("X = a, b", "'c'", "X = a, b, 'c'"),
    ("X = ['a',]", "'c'", "X = ['a', 'c',]"),
    ("X: list[str] = ['a', 'b']", "'c'", "X: list[str] = ['a', 'b', 'c']"),
    ("A = X = ['a']", "'c'", "A = X = ['a', 'c']"),
    ("X = [\n    'a'\n]", "'c'", "X = [\n    'a',\n    'c'\n]"),
    ("X = [\n    'a',  # first\n]", "'c'", "X = [\n    'a',  # first\n    'c',\n]"),
    ("X = [\n    'a'  # first\n]", "'c'", "X = [\n    'a',  # first\n    'c'\n]"),
    ("X = (\n    'a',\n    'b',\n)", "'c'", "X = (\n    'a',\n    'b',\n    'c',\n)"),
    ("X = ['a',\n     'b']", "'c'", "X = ['a',\n     'b',\n     'c']"),
    ("X = ['a']", "{'k': [1, 2]}", "X = ['a', {'k': [1, 2]}]"),
    ("X = [\n    # add values here\n]", "'c'", "X = [\n    # add values here\n    'c',\n]"),
    ("X = [\n]", "'c'", "X = [\n    'c',\n]"),
    ("X = (\n)", "'c'", "X = (\n    'c',\n)"),
    ("X = [  # values\n]", "'c'", "X = [  # values\n    'c',\n]"),
    ("X = [\n  # two spaces\n\n]", "'c'", "X = [\n  # two spaces\n\n  'c',\n]"),
]


@pytest.mark.parametrize(("before", "value", "after"), APPEND, ids=[b for b, _, _ in APPEND])
def test_append_to_list(before: str, value: str, after: str) -> None:
    assert _apply(before + "\n", _append(Variable("X"), value)) == after + "\n"


def test_append_to_an_empty_multi_line_list_in_a_class() -> None:
    source = "class Config:\n    hosts = [\n        # hosts\n    ]\n"
    result = _apply(source, _append(Class("Config").variable("hosts"), "'a'"))
    assert result == "class Config:\n    hosts = [\n        # hosts\n        'a',\n    ]\n"


def test_append_to_list_in_a_class_keeps_comments() -> None:
    source = "class Config:\n    # Hosts we serve.\n    hosts = ['a']  # more later\n"
    result = _apply(source, _append(Class("Config").variable("hosts"), "'b'"))
    assert result == "class Config:\n    # Hosts we serve.\n    hosts = ['a', 'b']  # more later\n"


@pytest.mark.parametrize(
    "source",
    ["X = ['c']", 'X = ["c"]', "X = [\n    'c',  # here\n]", "X = ('a', 'c')", "X = [*rest, 'c']"],
)
def test_values_already_in_the_list_are_a_no_op(source: str) -> None:
    assert backend.apply(source + "\n", _append(Variable("X"), '"c"')) == source + "\n"


def test_starred_elements_are_not_values() -> None:
    assert _apply("X = [*c]\n", _append(Variable("X"), "c")) == "X = [*c, c]\n"


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("X = list()", r"variable 'X' is assigned a Call expression, not a list or tuple"),
        ("X = [1] + Y", r"variable 'X' is assigned a BinaryOperation expression"),
        ("X: list[int]", r"variable 'X' is assigned no value, not a list"),
    ],
)
def test_append_to_something_that_is_not_a_list(source: str, message: str) -> None:
    with pytest.raises(AnchorError, match=r"^AppendToList 'app/main.py': " + message):
        backend.apply(source + "\n", _append(Variable("X"), "1"))


# --- finding anchors -------------------------------------------------------------------

NOT_FOUND = [
    (Class("Setings"), "no class 'Setings' in the module; did you mean 'Settings'?"),
    (Function("Settings"), "no function 'Settings' in the module ('Settings' is a class there)"),
    (Function("zzz"), "no function 'zzz' in the module (functions there: create_app)"),
    (
        Class("Settings").function("lod"),
        "no function 'lod' in class 'Settings'; did you mean 'load'?",
    ),
    (
        Class("Settings").nested_class("Cache"),
        "no class 'Cache' in class 'Settings' (classes there: Database)",
    ),
    (Class("Nope").function("load"), "no class 'Nope' in the module (classes there: Settings)"),
    (
        Variable("x", within=Function("create_app")),
        "no variable 'x' in function 'create_app' (there are no variables there)",
    ),
    (
        Statement("app = FastAPI(debug=True)"),
        "no statement 'app = FastAPI(debug=True)' in the module; did you mean 'app = FastAPI()'?",
    ),
    (Statement("print(1)"), "no statement 'print(1)' in the module"),
]


@pytest.mark.parametrize(("anchor", "message"), NOT_FOUND, ids=[m for _, m in NOT_FOUND])
def test_missing_anchors_suggest_what_is_there(anchor: Anchor, message: str) -> None:
    op = _insert(anchor, "y = 1", "after")
    with pytest.raises(AnchorNotFoundError) as exc_info:
        backend.apply(MAIN, op)
    assert str(exc_info.value) == f"InsertInto 'app/main.py': {message}"


def test_ambiguous_anchors_give_the_lines() -> None:
    source = "@property\ndef x(self): ...\n\nx = 1\n\n@x.setter\ndef x(self, v): ...\n"
    with pytest.raises(AmbiguousAnchorError) as exc_info:
        backend.apply(source, _insert(Function("x"), "y = 1", "after"))
    assert str(exc_info.value) == (
        "InsertInto 'app/main.py': 2 statements match function 'x' in the module"
        " (lines 2 and 7); joinwright won't guess which one"
    )
    assert exc_info.value.hint == "Make the anchor more specific, e.g. with within=."
    with pytest.raises(AmbiguousAnchorError, match=r"\(lines 1, 2 and 3\)"):
        backend.apply("x = []\nx = []\nx = []\n", _append(Variable("x"), "1"))


def test_definitions_in_if_blocks_are_not_found() -> None:
    source = "if TYPE_CHECKING:\n    class A:\n        pass\n"
    with pytest.raises(AnchorNotFoundError, match=r"there are no classes there"):
        backend.apply(source, _insert(Class("A"), "x = 1"))


def test_invalid_code_is_a_plan_error() -> None:
    with pytest.raises(
        PlanError, match=r"^InsertInto 'app/main.py': code isn't valid Python: line 1"
    ):
        backend.apply(MAIN, _insert(Module(), "def ("))
    with pytest.raises(PlanError, match=r"code has no statements, only comments"):
        backend.apply(MAIN, _insert(Module(), "# nothing"))
    with pytest.raises(PlanError, match=r"Statement code isn't valid Python"):
        backend.apply(MAIN, _insert(Statement("x = ("), "y = 1", "after"))
    with pytest.raises(PlanError, match=r"Statement anchor must be one statement, not 2"):
        backend.apply(MAIN, _insert(Statement("a = 1\nb = 2"), "y = 1", "after"))
    with pytest.raises(PlanError, match=r"value isn't a valid Python expression: .*: 'x ='"):
        backend.apply("X = []\n", _append(Variable("X"), "x ="))


@dataclass(frozen=True)
class _Custom(Anchor):
    def describe(self) -> str:
        return "custom"


def test_unknown_anchors_are_not_supported() -> None:
    assert backend.supports(_insert(Class("A", within=Function("f")), "x = 1"))
    assert not backend.supports(ops.InsertInto("m.py", _Custom(), "x", position="after"))
    assert backend.supports(_insert(Module(), "x = 1"))


# --- properties ------------------------------------------------------------------------

_simple = st.sampled_from(["x = 1", "y = [1, 2]", "print('hi')", "app.run()", "z: int = 3"])
_defs = st.sampled_from(
    ["def f():\n    return 1", "class C:\n    pass", "async def g():\n    pass"]
)
_statements = st.lists(st.one_of(_simple, _defs, st.just("# comment"), st.just("")), max_size=6)
_anchors = st.sampled_from(
    [
        (Module(), "end"),
        (Module(), "start"),
        (Statement("x = 1"), "after"),
        (Statement("x = 1"), "before"),
        (Function("f"), "after"),
        (Class("C"), "end"),
        (Class("C"), "start"),
    ]
)


@given(
    statements=_statements,
    anchor=_anchors,
    code=st.sampled_from(["w = 0", "w = 0\nv = 1", "def h():\n    pass", "if w:\n    v = 1"]),
)
def test_insert_into_is_idempotent_and_keeps_everything_else(
    statements: list[str], anchor: tuple[Anchor, ops.Position], code: str
) -> None:
    source = "\n".join(statements) + "\n"
    op = ops.InsertInto("m.py", anchor[0], code, position=anchor[1])
    try:
        result = backend.apply(source, op)
    except (AnchorNotFoundError, AmbiguousAnchorError, ConflictError):
        return
    assert backend.apply(result, op) == result
    before = [ast.dump(node) for node in ast.parse(source).body]
    after = [ast.dump(node) for node in ast.parse(result).body]
    added = [ast.dump(node) for node in ast.parse(code).body]
    if result != source and isinstance(anchor[0], (Module, Statement, Function)):
        # Everything that was there is still there, in order, plus the code.
        assert sorted(after) == sorted(before + added)


# (layout with "{}" for the elements, the same layout when there are none)
_LAYOUTS = [
    ("[{}]", "[]"),
    ("({},)", "()"),
    ("[\n    {},\n]", "[\n]"),
    ("(\n    {},\n)", "(\n)"),
    ("[\n    {}\n]", "[\n    # add values here\n]"),
]


@given(
    elements=st.lists(st.sampled_from(["1", "'a'", "b", "(1, 2)", "[]"]), max_size=4),
    layout=st.sampled_from(_LAYOUTS),
    value=st.sampled_from(["1", '"a"', "b", "(1,2)", "c"]),
)
def test_append_to_list_is_idempotent(
    elements: list[str], layout: tuple[str, str], value: str
) -> None:
    template, empty = layout
    joiner = ",\n    " if "\n" in template else ", "
    source = f"X = {template.format(joiner.join(elements)) if elements else empty}\n"
    result = _apply(source, _append(Variable("X"), value))
    assign = ast.parse(result).body[0]
    assert isinstance(assign, ast.Assign) and isinstance(assign.value, (ast.List, ast.Tuple))
    dumps = [ast.dump(element) for element in assign.value.elts]
    wanted = ast.dump(ast.parse(value, mode="eval").body)
    existing = [ast.dump(ast.parse(e, mode="eval").body) for e in elements]
    assert dumps == existing + ([] if wanted in existing else [wanted])
    if "\n" in source.rstrip("\n"):  # one element per line stays one element per line
        added = int(wanted not in existing)
        assert result.count("\n") == source.count("\n") + added
