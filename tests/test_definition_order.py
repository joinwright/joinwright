"""An updated definition moves below what it now needs, or the run stops (ADR-0034)."""

import re
import textwrap
from pathlib import Path

import pytest

from joinwright import Operation, Plan, execute, ops
from joinwright.anchors import Class, Function, Module, Variable
from joinwright.backends._python_order import python_in_order
from joinwright.errors import ConflictError, HandEditError

from .test_prune import World, world
from .test_repeat import Cli, cli

__all__ = ["cli", "world"]  # the fixtures

G = "def g():\n    return 1"
G_LIMIT = "def g(n=LIMIT):\n    return n"
LIMIT = "LIMIT = 5"
MARKED = "# BEGIN joinwright:r\n{}\n# END joinwright:r"


def code(
    text: str, anchor: Module | Class | Function | None = None, path: str = "m.py"
) -> Operation:
    return ops.InsertInto(path, anchor or Module(), text)


def before(world: World, text: str, *old: str | Operation, path: str = "m.py") -> None:
    """A file with ``text``, in which the first run finds all of its code."""
    world.write(path, text)
    world.run(*(op if isinstance(op, Operation) else code(op, path=path) for op in old))
    assert world.read(path) == text


def update(world: World, *new: str | Operation, path: str = "m.py") -> tuple[str, ...]:
    """Run the new version; returns the warnings. A second run changes nothing."""
    plan = [op if isinstance(op, Operation) else code(op, path=path) for op in new]
    result = world.run(*plan)
    again = world.run(*plan)
    assert not again.has_changes
    assert not again.warnings
    return result.warnings


def stopped(world: World, *new: str | Operation) -> tuple[str, str]:
    """Run the new version, which is a conflict; returns the message and the hint."""
    text = world.read("m.py")
    with pytest.raises(ConflictError) as error:
        world.run(*(op if isinstance(op, Operation) else code(op) for op in new))
    assert world.read("m.py") == text
    assert "can't be updated:" in str(error.value)
    return str(error.value), error.value.hint or ""


def ran(world: World, path: str = "m.py") -> dict[str, object]:
    names: dict[str, object] = {"__name__": "m"}
    exec(compile(world.read(path), path, "exec"), names)
    return names


def moved(what: str, below: str, needs: str = "now needs") -> str:
    return f"moved {what} in m.py below {below}, which it {needs}."


# --- it moves -----------------------------------------------------------------------------


def test_it_moves_below_what_it_needs(world: World) -> None:
    world.write("m.py", "import os\n")
    world.run(code(G))
    assert update(world, LIMIT, G_LIMIT) == (moved("function 'g'", "LIMIT"),)
    assert world.read("m.py") == f"import os\n\n{LIMIT}\n\n\n{G_LIMIT}\n"
    assert world.manifest.edits
    world.run()  # it's still found by its name
    assert world.prune().changes


def test_the_order_in_the_plan_makes_no_difference(world: World) -> None:
    before(world, f"{G}\n", G)
    update(world, G_LIMIT, LIMIT)
    assert world.read("m.py") == f"{LIMIT}\n\n\n{G_LIMIT}\n"


@pytest.mark.parametrize(
    ("old", "new", "needed"),
    [
        (G, "@LIMIT\ndef g():\n    return 1", "def LIMIT(f):\n    return f"),
        (G, "async def g(*, n=LIMIT):\n    return n", LIMIT),
        (G, "def g(n: LIMIT):\n    return n", "LIMIT = int"),
        (G, "def g() -> LIMIT:\n    return 1", "import json as LIMIT"),
        (G, "def g(*a: LIMIT, **k: LIMIT):\n    return 1", "LIMIT: type = int"),
        ("class C:\n    a = 1", "class C(LIMIT):\n    a = 1", "class LIMIT:\n    pass"),
        ("class C:\n    a = 1", "class C(metaclass=LIMIT):\n    a = 1", "LIMIT = type"),
        ("class C:\n    a = 1", "class C:\n    a = LIMIT", LIMIT),
        ("class C:\n    a = 1", "class C:\n    a: LIMIT", LIMIT),
        ("class C:\n    a = 1", "class C:\n    def f(self, n=LIMIT):\n        pass", LIMIT),
        ("class C:\n    a = 1", "class C:\n    class D:\n        a = LIMIT", LIMIT),
        ("class C:\n    a = 1", "class C:\n    LIMIT = 1\n    class D:\n        a = LIMIT", LIMIT),
        (G, "def g(n=[LIMIT for _ in range(2)]):\n    return n", LIMIT),
        (G, "def g(n=[i for i in range(2) for j in LIMIT if i]):\n    return n", "LIMIT = [1]"),
        (G, "def g(n={i: LIMIT for i in range(2)}):\n    return n", LIMIT),
        (G, "def g(n=lambda x=LIMIT: x):\n    return n", LIMIT),
        (
            G,
            "def g(n=LIMIT):\n    return n",
            "try:\n    LIMIT = 1\nexcept ValueError:\n    LIMIT = 2",
        ),
        (G, "def g(n=LIMIT):\n    return n", "with open(__file__) as LIMIT:\n    pass"),
        ("class C:\n    a = 1", "class C:\n    if LIMIT:\n        a = 1", LIMIT),
        ("class C:\n    a = 1", "class C:\n    a = 1\n    a += LIMIT", LIMIT),
        ("class C:\n    a = 1", "class C:\n    for i in [1]:\n        a = i + LIMIT", LIMIT),
    ],
)
def test_what_counts(world: World, old: str, new: str, needed: str) -> None:
    before(world, f"{old}\n\n\ny = 1\n{needed}\n", old)
    (warning,) = update(world, new)
    assert warning.startswith("moved ")
    text = world.read("m.py")
    assert text.index(needed) < text.index(new)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (G, "def g():\n    return LIMIT"),
        (G, "def g(n: 'LIMIT' = 1):\n    return n"),
        (G, "def g[T: LIMIT](n: T):\n    return n"),
        (G, "def g(n=lambda: LIMIT):\n    return n"),
        (G, "def g(n=[lambda x: LIMIT]):\n    return n"),
        (G, "def g(n=[LIMIT for LIMIT in range(2)]):\n    return n"),
        (G, "def g(n=max([1], key=lambda LIMIT, *, j, k=1: LIMIT)):\n    return n"),
        ("class C:\n    a = 1", "class C:\n    def f(self):\n        return LIMIT"),
        ("class C:\n    a = 1", "class C:\n    LIMIT = 1\n    b = LIMIT"),
        ("class C:\n    a = 1", "class C:\n    for LIMIT in [1]:\n        b = LIMIT"),
        ("class C:\n    a = 1", "class C:\n    type A = LIMIT"),
        ("class LIMIT:\n    a = 1", "class LIMIT:\n    up: LIMIT"),
        (
            "class C:\n    a = 1",
            "class C:\n    try:\n        a = 1\n    except ValueError as LIMIT:\n        a = LIMIT",
        ),
        (
            "class C:\n    a = 1",
            "class C:\n    with open('x') as LIMIT:\n        a = LIMIT",
        ),
        (
            "class C:\n    a = 1",
            "class C:\n    match 1:\n        case [*LIMIT] | {**LIMIT}:\n            a = LIMIT",
        ),
        (
            "class C:\n    a = 1",
            "class C:\n    match 1:\n        case int() as LIMIT if LIMIT:\n            a = 1",
        ),
    ],
)
def test_what_doesnt_count(world: World, old: str, new: str) -> None:
    before(world, f"{old}\n\n\n{LIMIT}\n", old)
    assert update(world, new) == ()
    assert world.read("m.py") == f"{new}\n\n\n{LIMIT}\n"


def test_annotations_that_arent_evaluated(world: World) -> None:
    lazy = "from __future__ import annotations\n"
    before(world, f"{lazy}\n\n{G}\n\n\n{LIMIT}\n", G)
    assert update(world, "def g(n: LIMIT):\n    x: LIMIT = n") == ()
    before(world, f"{lazy}\n\n{C}\n\n\n{LIMIT}\n", C)
    assert update(world, "class C:\n    a: LIMIT = 1") == ()


def test_a_stub_has_no_order(world: World) -> None:
    before(world, "def g(): ...\n\n\nLIMIT = 5\n", "def g(): ...", path="m.pyi")
    assert update(world, "def g(n=LIMIT): ...", path="m.pyi") == ()


@pytest.mark.parametrize("above", ["", "LIMIT = 1\n\n\n"])
def test_nothing_new_changes_nothing(world: World, above: str) -> None:
    before(world, f"{above}{G_LIMIT}\n\n\nx = 1\nLIMIT = 5\n", G_LIMIT)
    new = "def g(n=LIMIT):\n    return n + 1"
    assert update(world, new) == ()
    assert world.read("m.py") == f"{above}{new}\n\n\nx = 1\nLIMIT = 5\n"


def test_a_name_thats_also_above_counts(world: World) -> None:
    before(world, f"LIMIT = 1\n\n\n{G}\n\n\nLIMIT = 5\n", G)
    assert update(world, G_LIMIT) == (moved("function 'g'", "LIMIT"),)
    assert world.read("m.py") == f"LIMIT = 1\n\nLIMIT = 5\n\n\n{G_LIMIT}\n"


def test_a_name_that_was_maybe_needed_and_is_above(world: World) -> None:
    old = "def g(n=max([1], key=lambda _: LIMIT)):\n    return n"
    before(world, f"LIMIT = 1\n\n\n{old}\n\n\nLIMIT = 5\n", old)
    assert update(world, G_LIMIT) == ()


def test_below_the_first_of_several(world: World) -> None:
    before(world, f"{G}\n\n\nLIMIT = 5\nx = g()\nLIMIT = 6\n", G)
    update(world, G_LIMIT)
    assert world.read("m.py") == f"LIMIT = 5\n\n\n{G_LIMIT}\n\n\nx = g()\nLIMIT = 6\n"


def test_below_all_of_a_block(world: World) -> None:
    block = "if True:\n    LIMIT = 5\n    # the end"
    before(world, f"{G}\n\n\n{block}\ny = 1; z = 2\n", G)
    update(world, G_LIMIT)
    assert world.read("m.py").endswith("\ny = 1; z = 2\n")
    assert ran(world)["y"] == 1


def test_several_keep_their_order(world: World) -> None:
    h, h_new = "def h():\n    return 2", "def h(n=LIMIT):\n    return n"
    before(world, f"{G}\n\n\n{h}\n\n\nx = 1\n", G, h)
    assert len(update(world, G_LIMIT, h_new, LIMIT)) == 2
    assert world.read("m.py") == f"x = 1\n{LIMIT}\n\n\n{G_LIMIT}\n\n\n{h_new}\n"


def test_one_follows_another_that_it_needs(world: World) -> None:
    c, d = "class C:\n    a = 1", "class D(C):\n    b = 1"
    before(world, f"{c}\n\n\n{d}\n\n\nx = 1\n", c, d)
    new = "class C:\n    a = LIMIT", "class D(C):\n    b = 2"
    assert update(world, LIMIT, *new) == (
        moved("class 'C'", "LIMIT"),
        moved("class 'D'", "C", "needs"),
    )
    assert world.read("m.py") == f"x = 1\n{LIMIT}\n\n\n{new[0]}\n\n\n{new[1]}\n"


def test_one_that_needs_another_that_moves(world: World) -> None:
    h = "def h():\n    return 2"
    before(world, f"{h}\n\n\n{G}\n\n\nx = 1\n", G, h)
    update(world, LIMIT, G_LIMIT, "def h(n=g()):\n    return n")
    names = ran(world)
    assert callable(names["h"]) and names["h"]() == 5


def test_one_that_cant_follow(world: World) -> None:
    c, d = "class C:\n    a = 1", "class D(C):\n    b = 1"
    before(world, f"{c}\n\n\n{d}\n\n\nLIMIT = 5\nx = D()\nB = 1\n", c, d)
    message, _ = stopped(world, "class C:\n    a = LIMIT", "class D(C):\n    b = B")
    assert "since class 'D', in between, uses C." in message
    assert "since x = D(), in between, uses D." in message
    assert message.startswith("2 definitions")


def test_in_a_function(world: World) -> None:
    text = "def f():\n    def g():\n        return 1\n\n    x = 1\n    LIMIT = 5\n    return g\n"
    before(world, text, code(G, Function("f")))
    result = world.run(code(G_LIMIT, Function("f")))
    assert result.warnings == (moved("function 'g'", "LIMIT"),)
    assert world.read("m.py") == (
        "def f():\n    x = 1\n    LIMIT = 5\n\n    def g(n=LIMIT):\n        return n\n\n"
        "    return g\n"
    )


def test_what_a_function_needs_from_outside_is_there_when_its_called(world: World) -> None:
    before(
        world, "def f():\n    def g():\n        return 1\n\n\nLIMIT = 5\n", code(G, Function("f"))
    )
    assert update(world, code(G_LIMIT, Function("f"))) == ()


def test_next_to_another_runs_statement(world: World) -> None:
    before(world, f"{G}\n", G)
    beside = ops.InsertInto("m.py", Function("g"), "y = 1", position="after")
    world.run(beside, gen="other")
    update(world, LIMIT, G_LIMIT)
    assert world.read("m.py") == f"y = 1\n{LIMIT}\n\n\n{G_LIMIT}\n"
    assert not world.run(beside, gen="other").has_changes


def test_another_runs_edit_inside_stops_it(world: World) -> None:
    before(world, f"{G}\n", G)
    world.run(code("print(1)", Function("g")), gen="other")
    text = world.read("m.py")
    with pytest.raises(HandEditError):
        world.run(code(LIMIT), code(G_LIMIT))
    kept = world.run(code(LIMIT), code(G_LIMIT), on_hand_edit="keep")
    assert not any("moved" in warning for warning in kept.warnings)
    assert world.read("m.py").startswith(text)


# --- comments and blank lines ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "stays"),
    [
        ("# mine\n", ""),
        ("# a heading\n\n# mine\n", "# a heading\n\n"),
        ("#!/usr/bin/env python\n# mine\n", "#!/usr/bin/env python\n"),
        ("# Copyright me\n# All of it\n", "# Copyright me\n# All of it\n"),
        ("# ruff: noqa\n", "# ruff: noqa\n"),
    ],
)
def test_comments_above(world: World, header: str, stays: str) -> None:
    before(world, f"{header}{G}\n\n\nx = 1\n", G)
    update(world, LIMIT, G_LIMIT)
    goes = header.removeprefix(stays)
    text = world.read("m.py")
    assert text.startswith(stays)
    assert text.endswith(f"x = 1\n{LIMIT}\n\n\n{goes}{G_LIMIT}\n")


def test_a_comment_below_that_belongs_to_what_follows(world: World) -> None:
    before(world, f"{G}\n\n    # in g\n# about x\nx = 1", G)
    world.run(code(LIMIT), code(G_LIMIT), on_hand_edit="overwrite")
    text = world.read("m.py")
    assert "# about x\nx = 1\n" in text
    assert "\n\n\n\n" not in text


def test_without_a_line_break_at_the_end(world: World) -> None:
    before(world, f"{G}\n\n\nLIMIT = 5", G)
    update(world, G_LIMIT)
    assert world.read("m.py") == f"LIMIT = 5\n\n\n{G_LIMIT}"


def test_a_byte_order_mark_stays_first(world: World) -> None:
    before(world, f"\ufeff{G}\n\n\nLIMIT = 5\n", G)
    update(world, G_LIMIT)
    assert world.read("m.py") == f"\ufeffLIMIT = 5\n\n\n{G_LIMIT}\n"


def test_below_a_region(world: World) -> None:
    region = MARKED.format("LIMIT = 5\ny = 1")
    before(world, f"x = 1\n\n\n{G}\n\n\n{region}\nz = 1\n", G)
    update(world, G_LIMIT)
    assert world.read("m.py") == f"x = 1\n\n{region}\n\n\n{G_LIMIT}\n\n\nz = 1\n"


# --- it can't move --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("between", "reason"),
    [
        ("x = g()", "x = g(), in between, uses g"),
        ("x = g()  # mine", "x = g(), in between, uses g"),
        ("@g\ndef f(): ...", "function 'f', in between, uses g"),
        ("class D(g): ...", "class 'D', in between, uses g"),
        ("register(g)", "register(g), in between, uses g"),
        ("get(lambda: g())", "get(lambda: g()), in between, uses g"),
        ("(lambda: g())()", "(lambda: g())(), in between, uses g"),
        ("def main():\n    g()\n\n\nmain()", "main(), in between, uses main, which leads to g"),
        (
            "def run():\n    g()\n\n\ndef main():\n    run()\n\n\nregister(main)",
            "register(main), in between, uses main, which leads to g through run",
        ),
        (
            "def a(n):\n    b(n)\n\n\ndef b(n):\n    a(n), c(n)\n\n\ndef c(n):\n    g()\n\n\na(1)",
            "a(1), in between, uses a, which leads to g through b and c",
        ),
        (
            "class K:\n    def f(self):\n        g()\n\n\nK().f()",
            "K().f(), in between, uses K, which leads to g",
        ),
        ("main = lambda: g()\nmain()", "main(), in between, uses main, which leads to g"),
        (
            "if 1:\n    def main():\n        global z\n        z = g()\nmain()",
            "main(), in between, uses main, which leads to g",
        ),
        ('g = lambda: "mine"', 'g = lambda: "mine", in between, gives g a new value'),
        ("import g", "import g, in between, gives g a new value"),
        ("del g", "del g, in between, deletes g"),
        ("SIZE = 2", "SIZE = 2, in between, gives SIZE a new value, and g needs that too"),
        ("v = [g := i for i in ()]", "v = [g := i for i in ()], in between, gives g a new value"),
        (
            "try: ...\nexcept ValueError as SIZE: ...",
            "try: ..., in between, deletes SIZE, and g needs that too",
        ),
        ("SIZE += 2", "SIZE += 2, in between, gives SIZE a new value, and g needs that too"),
        (
            "for SIZE in []: ...",
            "for SIZE in []: ..., in between, gives SIZE a new value, and g needs that too",
        ),
        ("del SIZE", "del SIZE, in between, deletes SIZE, and g needs that too"),
    ],
)
def test_whats_in_the_way(world: World, between: str, reason: str) -> None:
    old, new = "def g(a=SIZE):\n    return a", "def g(a=SIZE, n=LIMIT):\n    return a"
    before(world, f"SIZE = 1\n\n\n{old}\n\n\n{between}\n", old)
    message, hint = stopped(world, new, LIMIT)
    assert message == (
        "1 definition can't be updated:\n  m.py: function 'g' now needs LIMIT, which this run would"
        f" add below it. It can't move there, since {reason}.\nNothing was written."
    )
    assert hint == (
        "Put this above function 'g' in m.py and run again. --overwrite can't replace it.\n"
        "  LIMIT = 5\nIt has to be the same code, or the run still adds its own below. Only"
        " spacing, quotes and comments can differ."
    )


@pytest.mark.parametrize(
    "between",
    [
        "def f():\n    return g()",
        "def f(g):\n    return g()\n\n\nf(1)",
        "h = [lambda: g()]",
        "class K:\n    def f(self):\n        return g()",
        "SIZE: int",
        "v = {g for g in (1, 2)}",
        "v = {g: SIZE for SIZE in (1, 2) for g in (1, 2)}",
        "if 1:\n    def f():\n        global SIZE\n        del SIZE",
        "def f():\n    try: ...\n    except ValueError as g: ...\n    g\n\n\nf()",
        "OTHER = SIZE",
        "import os\nos.x = 1\nos.x += 1",
        "def f(*, k): ...",
    ],
)
def test_whats_not_in_the_way(world: World, between: str) -> None:
    old, new = "def g(a=SIZE):\n    return a", "def g(a=SIZE, n=LIMIT):\n    return a"
    before(world, f"SIZE = 1\n\n\n{old}\n\n\n{between}\n", old)
    assert update(world, new, LIMIT) == (moved("function 'g'", "LIMIT"),)


def test_a_second_value_on_the_way_to_another_name(world: World) -> None:
    before(world, f"{G}\n\n\nLIMIT = 5\nLIMIT = 6\nSIZE = 1\n", G)
    message, _ = stopped(world, "def g(n=LIMIT, a=SIZE):\n    return n")
    assert "since LIMIT = 6, in between, gives LIMIT a new value, and g needs that too." in message


def test_a_name_only_needed_later_is_no_obstacle(world: World) -> None:
    old = "def g(f=max([1], key=lambda _: SIZE)):\n    return f"
    before(world, f"{old}\n\n\nSIZE = 1\n", old)
    new = "def g(f=max([1], key=lambda _: SIZE), n=LIMIT):\n    return f"
    assert update(world, new, LIMIT) == (moved("function 'g'", "LIMIT"),)


def test_in_a_class_above_it(world: World) -> None:
    before(
        world,
        "class K:\n    def size(self):\n        return 1\n",
        code("def size(self):\n    return 1", Class("K")),
    )
    size = code("def size(self, n=LIMIT):\n    return n", Class("K"))
    message, hint = stopped(world, size, LIMIT)
    assert "since it's in class 'K', which is above LIMIT." in message
    assert hint.startswith("Put this above class 'K' in m.py")
    world.write("m.py", f"{LIMIT}\n\n\n{world.read('m.py')}")
    assert update(world, size, LIMIT) == ()


def test_in_a_class_in_a_class(world: World) -> None:
    text = "class A:\n    class K:\n        a = 1\n\n        def f(self):\n            return 1\n"
    inner = Class("K", within=Class("A"))
    before(world, text, code("def f(self):\n    return 1", inner))
    message, _ = stopped(world, code("def f(self, a=a, n=LIMIT):\n    return n", inner), LIMIT)
    assert "since it's in class 'A', which is above LIMIT." in message


def test_two_that_need_each_other(world: World) -> None:
    a, b = "class A:\n    x = 1", "class B:\n    x = 1"
    before(world, f"{a}\n\n\n{b}\n", a, b)
    message, hint = stopped(world, "class A(B):\n    x = 1", "class B(A):\n    x = 1")
    assert "since class 'B' needs it too." in message
    assert hint.startswith("No order of the two works, since class 'B' needs class 'A' itself")


def test_through_a_third(world: World) -> None:
    before(world, f"{G}\n\n\nB = g()\nA = B\n", G)
    message, hint = stopped(world, "def g(n=A):\n    return n")
    assert "since A = B needs it too." in message
    assert "change the generator" in hint


def test_in_a_region(world: World) -> None:
    before(world, f"{MARKED.format(G)}\n", G)
    message, hint = stopped(world, G_LIMIT, LIMIT)
    assert "since it's in the region 'r'." in message
    assert hint.startswith("Put this above the region 'r' in m.py")
    world.write("m.py", f"{LIMIT}\n{world.read('m.py')}")
    assert update(world, G_LIMIT, LIMIT) == ()


def test_without_a_manifest(tmp_path: Path) -> None:
    (tmp_path / "m.py").write_text(f"{G}\n\n\nx = g()\n{LIMIT}\n")
    plan = Plan([ops.InsertInto("m.py", Module(), G_LIMIT, replace=True)])
    with pytest.raises(ConflictError, match="1 definition can't be updated"):
        execute(plan, tmp_path, dry_run=False)


def test_listed_with_the_others(world: World) -> None:
    h = "def h():\n    return 1"
    before(world, f"{G}\n\n\n{h}\n\n\nx = g() + h()\n\n\ndef mine():\n    return 1\n", G, h)
    new = G_LIMIT, "def h(n=LIMIT):\n    return n", LIMIT
    message, hint = stopped(world, *new)
    assert message.startswith("2 definitions can't be updated:\n")
    assert hint.count("Put this above") == 2
    message, hint = stopped(world, *new, "def mine():\n    return 2")
    assert "already defines 'mine'" in message
    assert message.count("Nothing was written.") == 1
    assert "2 definitions can't be updated:\n" in message
    assert "--overwrite to replace it" in hint and "Put this above" in hint


# --- following the hint ---------------------------------------------------------------------


def follow(text: str, hint: str) -> str:
    """Do what the hint says: take the code from the message, and put it where that says."""
    if match := re.match(
        r"Put this above (.+?) in m\.py(, remove .+? further down,)? and run again\..*?\n"
        r"((?:  .*\n|\n)+)It has to be the same",
        hint,
    ):
        where, clean, block = match.groups()
        block = textwrap.dedent(block)
        parts = [block]
        for part in block.splitlines() if clean else ():
            text = text.replace(f"\n{part}\n", "\n")
    else:
        match = re.match(
            r"Move (.+) above (.+?) in m\.py(?:, in this order,)? and run again\.", hint
        )
        assert match, hint
        where, parts = match[2], []
        whole = text.splitlines(keepends=True)
        for label in re.split(r", (?!with)| and ", match[1].replace(", with its markers", "")):
            if line := re.search(r" \(line (\d+)\)$", label):  # to the end of the block
                rest = whole[int(line[1]) - 1 :]
                assert rest[0].startswith(label[: line.start()])
                more = (" ", "\n", "finally")
                size = next((i for i, s in enumerate(rest) if i and not s.startswith(more)), None)
                parts.append("".join(rest[:size]))
                text = text.replace(parts[-1], "", 1)
                continue
            pattern = rf"^{re.escape(label)}.*\n"
            if name := re.fullmatch(r"(function|class|the region) '(\w+)'", label):
                pattern = (
                    rf"^# BEGIN joinwright:{name[2]}\n(?:.*\n)*?# END.*\n"
                    if name[1] == "the region"
                    else rf"^(?:def|class) {name[2]}\b.*\n(?:[ ].*\n)+"
                )
            found = re.search(pattern, text, re.MULTILINE)
            assert found, label
            text = text[: found.start()] + text[found.end() :]
            parts.append(found[0])
    name = re.search(r"'(\w+)'", where)
    assert name
    anchor = re.search(rf"^(?:def|class|# BEGIN joinwright:) ?{name[1]}\b", text, re.MULTILINE)
    assert anchor
    return text[: anchor.start()] + "".join(parts) + text[anchor.start() :]


ADD, MOVE = "Put this above function 'g'", "Move "


@pytest.mark.parametrize(
    ("text", "new", "hint", "result"),
    [
        (f"{G}\nx = g()\n", [LIMIT, G_LIMIT], f"{ADD} in m.py and", 5),
        (f"LIMIT = 7\n{G}\nx = g()\n", [LIMIT, G_LIMIT], f"{ADD} in m.py and", 5),
        (
            f"{G}\nx = g()\nLIMIT = 5\n",
            [G_LIMIT],
            "Move LIMIT = 5 above function 'g' in m.py and",
            5,
        ),
        (
            f"{G}\nx = g()\ndef LIMIT():\n    return 5\n",
            ["def g(n=LIMIT()):\n    return n"],
            "Move function 'LIMIT' above",
            5,
        ),
        (
            f"{G}\nx = g()\nBASE = 5\nLIMIT = BASE\n",
            [G_LIMIT],
            "Move BASE = 5 and LIMIT = BASE above function 'g' in m.py, in this order, and",
            5,
        ),
        (f"{G}\nx = g()\n", ["BASE = 5", "LIMIT = BASE", G_LIMIT], f"{ADD} in m.py and", 5),
        (
            f"{G}\nx = g()\nBASE = 5\n",
            ["LIMIT = BASE", G_LIMIT],
            f"{ADD} in m.py, remove what's there of it further down, and",
            5,
        ),
        (f"{G}\nx = g()\n", ["OTHER = 6\nLIMIT = 5", G_LIMIT], f"{ADD} in m.py and", 5),
        (
            f"{G}\nx = g()\nLIMIT = 5\nLIMIT = 6\n",
            [G_LIMIT],
            "Move LIMIT = 5 and LIMIT = 6 above",
            6,
        ),
        (
            f"{G}\nx = g()\nif True:\n    LIMIT = 2\nif True:\n    LIMIT = 9\n",
            [G_LIMIT],
            "Move if True: (line 4) and if True: (line 6) above function 'g' in m.py, in this",
            9,
        ),
        (
            f"{G}\nx = g()\ntry:\n    LIMIT = 5\nfinally: ...\n",
            [G_LIMIT],
            "Move try: (line 4) above",
            5,
        ),
        (
            f"{G}\nx = g()\nLIMIT = 5\nBASE = 1\nLIMIT = 5\n",
            [G_LIMIT],
            "Move LIMIT = 5 (line 4) and LIMIT = 5 (line 6) above",
            5,
        ),
        (
            f"{G}\nx = g()\n{MARKED.format('BASE = 5')}\nLIMIT = BASE\n",
            [G_LIMIT],
            "Move the region 'r', with its markers and LIMIT = BASE above",
            5,
        ),
        (
            f"{G}\nx = g()\n{MARKED.format('BASE = 5')}\n",
            [ops.ReplaceRegion("m.py", "r", "BASE = 5\nLIMIT = 5\n"), G_LIMIT],
            "Move the region 'r', with its markers above",
            5,
        ),
        (
            f"{G}\nx = g()\n",
            [ops.ReplaceRegion("m.py", "r", "LIMIT = 5\n", position="end"), G_LIMIT],
            f"{ADD} in m.py and",
            5,
        ),
        (
            f"{G}\nx = g()\n",
            [ops.AddImport("m.py", "string", ("digits",)), "def g(n=digits):\n    return n"],
            "",
            "0123456789",
        ),
        (
            f"{G}\nx = g()\nimport os\n",
            [ops.AddImport("m.py", "string", ("digits",)), "def g(n=digits):\n    return n"],
            "",
            "0123456789",
        ),
    ],
)
def test_following_the_hint(
    world: World, text: str, new: list[str | Operation], hint: str, result: object
) -> None:
    if "BEGIN" in text:
        before(world, text, G, ops.ReplaceRegion("m.py", "r", "BASE = 5\n"))
    region = [ops.ReplaceRegion("m.py", "r", "BASE = 5\n")] if "BEGIN" in text else []
    before(world, text, G, *region)
    if hint:
        _, said = stopped(world, *new)
        assert said.startswith(hint)
        world.write("m.py", follow(text, said))
    assert update(world, *new) == ()
    assert ran(world)["x"] == result


def test_a_changed_statement_is_moved_as_it_was(world: World) -> None:
    before(world, f"{G}\nx = g()\nLIMIT = 4\n", G, "LIMIT = 4")
    message, hint = stopped(world, LIMIT, G_LIMIT)
    assert "LIMIT, which is defined below it" in message
    assert hint.startswith("Move LIMIT = 4 above function 'g'")
    world.write("m.py", follow(world.read("m.py"), hint))
    update(world, LIMIT, G_LIMIT)
    assert ran(world)["x"] == 5


@pytest.mark.parametrize("line", ["LIMIT=5", "LIMIT = (5)", "LIMIT = 5  # mine"])
def test_another_style_is_the_same_code(world: World, line: str) -> None:
    before(world, f"{line}\n{G}\nx = g()\n", G)
    assert update(world, LIMIT, G_LIMIT) == ()


@pytest.mark.parametrize("line", ["LIMIT = 7", "LIMIT: int = 5"])
def test_another_value_isnt(world: World, line: str) -> None:
    before(world, f"{line}\n{G}\nx = g()\n", G)
    _, hint = stopped(world, LIMIT, G_LIMIT)
    assert hint.endswith(f"can differ. The {line} above it isn't the same.")


SEVERAL = (
    "LIMIT has more than one value in m.py, and {} uses it in between, so moving them would change"
    " that. In the generator, give function 'g' a name of its own for what it needs. --overwrite"
    " can't replace it."
)


@pytest.mark.parametrize(
    ("text", "new", "user"),
    [
        (f"{G}\nx = g()\nLIMIT = 5\npage = LIMIT * 2\nLIMIT = 6\n", [G_LIMIT], "page = LIMIT * 2"),
        (
            f"{G}\nx = g()\nLIMIT = 5\ndef f():\n    return LIMIT\ny = f()\nLIMIT = 6\n",
            [G_LIMIT],
            "y = f()",
        ),
        (f"LIMIT = 7\n{G}\nx = g()\npage = LIMIT\n", [LIMIT, G_LIMIT], "page = LIMIT"),
        (
            f"{G}\nx = g()\nLIMIT = 1\nif LIMIT:\n    y = 1\nLIMIT = 2\n",
            [G_LIMIT],
            "if LIMIT: (line 5)",
        ),
    ],
)
def test_several_values_that_are_used_in_between(
    world: World, text: str, new: list[str], user: str
) -> None:
    before(world, text, G)
    _, hint = stopped(world, *new)
    assert hint == SEVERAL.format(user)


@pytest.mark.parametrize(
    ("text", "what"),
    [
        ("LIMIT = 1\ndel LIMIT\nLIMIT = 2\n", "del LIMIT"),
        ("try:\n    int('x')\nexcept ValueError as LIMIT:\n    pass\nLIMIT = 2\n", "try: (line 4)"),
    ],
)
def test_a_value_that_would_be_deleted_after_the_move(world: World, text: str, what: str) -> None:
    before(world, f"{G}\nx = g()\n{text}", G)
    _, hint = stopped(world, G_LIMIT)
    assert hint == SEVERAL.format(what).replace("uses it", "deletes it")


# --- what it may need -----------------------------------------------------------------------

FIELD = "class C:\n    a = field(default_factory=lambda: LIMIT)"
C = "class C:\n    a = 1"
HEAD = "from dataclasses import field\n\n\n"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (G, "def g(n=list(map(lambda i: i * LIMIT, [1]))):\n    return n"),
        (G, "def g(n=max([1], key=lambda i: LIMIT)):\n    return n"),
        (G, "def g(n=dict(a=[lambda: LIMIT])):\n    return n"),
        (G, "def g(n=(lambda: LIMIT)()):\n    return n"),
        (C, FIELD),
    ],
)
def test_a_function_thats_passed_to_a_call(world: World, old: str, new: str) -> None:
    name, what = ("g", "function 'g'") if old == G else ("C", "class 'C'")
    before(world, f"{HEAD}{old}\n", old)
    assert update(world, LIMIT, new) == (moved(what, "LIMIT", "may now need"),)
    ran(world)

    before(world, f"{HEAD}{old}\n\n\nx = {name}()\n", old)
    assert update(world, LIMIT, new) == (
        f"{what} in m.py may now need LIMIT, which is defined below it. It wasn't moved, since"
        f" x = {name}(), in between, uses {name}. If m.py fails, move LIMIT above {what}.",
    )
    assert world.read("m.py") == f"{HEAD}{new}\n\n\nx = {name}()\n{LIMIT}\n"


def test_what_it_may_have_needed_before(world: World) -> None:
    before(world, f"{HEAD}{FIELD}\n\n\n{LIMIT}\n", FIELD)
    assert update(world, f"{FIELD}\n    b = 1") == ()


def test_as_far_as_it_can(world: World) -> None:
    before(world, f"{G}\n\n\nLIMIT = 5\nA = 1\nx = g()\nB = 2\nC = 3\n", G)
    new = "def g(n=LIMIT, f=max([1], key=lambda i: A + B + C)):\n    return n"
    warnings = update(world, new)
    assert warnings[-1] == moved("function 'g'", "A", "may now need")
    assert [w[:50] for w in warnings[:2]] == [
        f"function 'g' in m.py may now need {name}, which is defined"[:50] for name in "BC"
    ]
    assert world.read("m.py").startswith("LIMIT = 5\nA = 1\n\n\ndef g(")


def test_no_further_up_for_what_it_may_need(world: World) -> None:
    before(world, f"{G}\n\n\nA = 1\nLIMIT = 5\n", G)
    new = "def g(n=LIMIT, f=max([1], key=lambda i: A)):\n    return n"
    assert update(world, new) == (moved("function 'g'", "LIMIT"),)
    assert world.read("m.py").startswith("A = 1\nLIMIT = 5\n")


def test_in_a_class_above_what_it_may_need(world: World) -> None:
    old = "def f(self):\n    return 1"
    before(world, "class K:\n    def f(self):\n        return 1\n", code(old, Class("K")))
    (warning,) = update(
        world,
        code("def f(self, n=max([1], key=lambda i: LIMIT)):\n    return n", Class("K")),
        LIMIT,
    )
    assert (
        "since it's in class 'K', which is above LIMIT. If m.py fails, move LIMIT above class"
        in warning
    )


# --- what's left alone ----------------------------------------------------------------------


def test_a_file_that_the_plan_creates(world: World) -> None:
    file = ops.CreateFile("m.py", "x = 1\n")
    world.run(file, code(G))
    result = world.run(file, code(G_LIMIT), code(LIMIT))
    assert not result.warnings
    assert world.read("m.py").index("def g") < world.read("m.py").index("LIMIT = 5")


def test_a_definition_that_there_are_two_of(world: World) -> None:
    text = f"class K:\n    def g(self):\n        return 1\n\n\n{G}\n"
    before(world, text, G)
    world.write("m.py", text + "\n\nclass K:\n    a = 1\n")
    update(
        world, G_LIMIT, LIMIT, ops.InsertInto("m.py", Variable("LIMIT"), "z = 1", position="after")
    )
    assert ran(world)["z"] == 1


def test_code_that_this_python_cant_read() -> None:
    def order(text: str, new: str) -> str:
        return python_in_order(f"{G}\n", text, [ops.InsertInto("m.py", Module(), new)]).text

    text = f"{G_LIMIT}\n\n\n{LIMIT}\n"
    assert order(text, G_LIMIT) != text
    assert order(text + "x = = 1\n", G_LIMIT) == text + "x = = 1\n"
    assert order(text, "def g(:") == text


def test_a_class_that_wasnt_there() -> None:
    member = ops.InsertInto("m.py", Class("K"), "def f(n=LIMIT): ...")
    text = "class K:\n    def f(n=LIMIT): ...\n\n\nLIMIT = 5\n"
    assert python_in_order("", text, [member]).text == text


def test_a_run_that_changes_nothing() -> None:
    assert python_in_order(G, G, [ops.InsertInto("m.py", Module(), G)]).text == G


def test_a_method_that_needed_it_before(world: World) -> None:
    old = "def f(self, n=max([1], key=lambda _: LIMIT)):\n    return n"
    text = f"class K:\n{textwrap.indent(old, '    ')}\n\n\n{LIMIT}\n"
    before(world, text, code(old, Class("K")))
    assert update(world, code(old + " + 1", Class("K"))) == ()


def test_what_the_hint_goes_through(world: World) -> None:
    """``B`` is found twice, ``A`` is above already, and ``C`` only comes later."""
    text = f"A = 1\n{G}\nx = g()\nB = A\nLIMIT = B\nSIZE = [B, lambda: C]\nC = 1\n"
    before(world, text, G)
    new = "def g(n=LIMIT, a=SIZE):\n    return n"
    _, hint = stopped(world, new)
    assert hint.startswith("Move B = A, LIMIT = B and SIZE = [B, lambda: C] above")


def test_a_name_above_doesnt_lead_back(world: World) -> None:
    before(world, f"B = 1\n\n\n{G}\n\n\nLIMIT = B\nB = g()\n", G)
    assert update(world, G_LIMIT) == (moved("function 'g'", "LIMIT"),)


def test_regenerate_with_a_new_version(cli: Cli) -> None:
    def version(*code: str) -> str:
        made = ", ".join(f"ops.InsertInto('m.py', Module(), {text!r})" for text in code)
        return f"""
from joinwright.anchors import Module


@generator("gen")
def gen(opts, ctx: Context) -> Plan:
    return Plan([{made}])
"""

    cli.write("m.py", "import os\n")
    cli.generator(version(G))
    cli("run gen")
    cli.generator(version(G_LIMIT, LIMIT))
    assert "moved function 'g' in m.py below LIMIT, which it now needs." in cli("regenerate")
    assert cli.read("m.py") == f"import os\n\n{LIMIT}\n\n\n{G_LIMIT}\n"
    cli("regenerate --check")
    cli("status --check")

    cli.write("m.py", f"import os\n\n\n{G}\n\n\nx = g()\n")
    cli.generator(version(G))
    cli("regenerate --overwrite --restore")
    cli.generator(version(G_LIMIT, LIMIT))
    assert "Put this above function 'g' in m.py and run again." in cli("regenerate", 3)
    assert cli("run gen", 3) == (
        "Error: 1 definition can't be updated:\n"
        "  m.py: function 'g' now needs LIMIT, which this run would add below it. It can't move"
        " there, since x = g(), in between, uses g.\nNothing was written.\n"
        "Put this above function 'g' in m.py and run again. --overwrite can't replace it.\n"
        "  LIMIT = 5\nIt has to be the same code, or the run still adds its own below. Only"
        " spacing, quotes and comments can differ.\n"
    )


# --- names that only exist for a moment -----------------------------------------------------

USER = """from dataclasses import dataclass, field, fields


@dataclass
class User:
    name: str = ''


"""


@pytest.mark.parametrize(
    "columns",
    [
        "COLUMNS = [field.name for field in fields(User)]",
        "LABELS = [field.title() for field in ('a', 'b')]",
        "LABELS = {field: 1 for field in ('a', 'b')}",
        "LABELS = {field for field in ('a', 'b')}",
        "LABELS = list(field for field in ('a', 'b'))",
    ],
)
def test_the_target_of_a_comprehension_isnt_a_name_of_the_file(world: World, columns: str) -> None:
    old = "@dataclass\nclass User:\n    name: str = ''"
    before(world, f"{USER}{columns}\n", old)
    new = f"{old}\n    tags: list[str] = field(default_factory=list)"
    assert update(world, new) == ()
    assert world.read("m.py") == f"{USER}{columns}\n".replace(old, new)
    ran(world)


def test_a_walrus_in_a_comprehension_is(world: World) -> None:
    before(world, f"{G}\n\n\nx = [LIMIT := i for i in (1, 5)]\n", G)
    assert update(world, G_LIMIT) == (moved("function 'g'", "LIMIT"),)
    ran(world)


def test_the_name_of_an_exception_is_deleted_again(world: World) -> None:
    caught = "try:\n    int('x')\nexcept ValueError as LIMIT:\n    pass"
    text = f"LIMIT = 1\n\n\n{G}\n\n\nx = g()\n{caught}\n"
    before(world, text, G)
    assert update(world, G_LIMIT) == ()
    assert world.read("m.py") == text.replace(G, G_LIMIT)


def test_what_happens_before_the_first_value_makes_no_difference(world: World) -> None:
    caught = "try:\n    pass\nexcept ValueError as LIMIT:\n    pass"
    before(world, f"{G}\n\n\n{caught}\nLIMIT = 5\n", G)
    assert update(world, G_LIMIT) == (moved("function 'g'", "LIMIT"),)
