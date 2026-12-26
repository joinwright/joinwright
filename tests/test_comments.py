"""An update never drops a comment that joinwright has no record of (ADR-0037)."""

import re

import pytest

from joinwright import Operation, ops
from joinwright._status import status
from joinwright.anchors import Class, Function, Module, Variable
from joinwright.backends._comments import Commented, compare
from joinwright.errors import ConflictError, HandEditError

from .test_prune import World, no_longer, world
from .test_repeat import Cli, cli

__all__ = ["cli", "world"]  # the fixtures

NO_RECORD = "drop a comment that joinwright has no record of: "


def code(text: str, anchor: Module | Class | Function | None = None, **more: str) -> Operation:
    return ops.InsertInto("m.py", anchor or Module(), text, **more)  # type: ignore[arg-type]


def g(value: int = 1, note: str = "", above: str = "", beside: str = "") -> str:
    """A version of a function, with the comments that are given."""
    lines = [above, "def g():", f"    {note}" if note else "", f"    return {value}  {beside}"]
    return "\n".join(line.rstrip() for line in lines if line)


def start(world: World, text: str, *old: str | Operation, gen: str = "gen") -> None:
    """Run the first version, and then change the file to ``text``."""
    world.write("m.py", "import os\n")
    world.run(*(op if isinstance(op, Operation) else code(op) for op in old), gen=gen)
    world.write("m.py", text)


def run(world: World, *new: str | Operation, **settings: object) -> tuple[str, ...]:
    """Run a version that goes through. The second time, nothing changes."""
    plan = [op if isinstance(op, Operation) else code(op) for op in new]
    result = world.run(*plan, **settings)  # type: ignore[arg-type]
    if settings.get("on_hand_edit") != "keep":
        again = world.run(*plan)
        assert not again.has_changes
        assert not again.manifest_updated
        assert not again.warnings
    return result.warnings


def stopped(world: World, *new: str | Operation) -> tuple[list[str], str]:
    """Run a version that stops; returns what it would drop, and the hint."""
    text, manifest = world.read("m.py"), world.manifest
    with pytest.raises(HandEditError) as error:
        world.run(*(op if isinstance(op, Operation) else code(op) for op in new))
    assert world.read("m.py") == text
    assert world.manifest == manifest
    lines = [line.strip() for line in str(error.value).splitlines()]
    assert "changed by hand" in lines[0]
    assert lines[-1] == "Nothing was written."
    return [line for line in lines if "would" in line], error.value.hint or ""


def recorded(world: World) -> str:
    (edit,) = world.manifest.edits
    return edit.code or ""


# --- which comments are in the way ----------------------------------------------------------

CLASS = "class C:\n    a = 1\n\n    def f(self):\n        return 1"
DECORATED = "@one\n@two\ndef g():\n    return 1"


@pytest.mark.parametrize(
    ("old", "new", "changed"),
    [
        (g(), g(2), "def g():\n    # mine\n    return 1"),
        (g(), g(2), "def g():\n    return 1\n    # mine"),
        (g(), g(2), "def g():  # mine\n    return 1"),
        (g(), g(2), "def g():\n    return 1  # mine"),
        ("def g(): return 1", "def g(): return 2", "def g(): return 1  # mine"),
        (DECORATED, DECORATED.replace("1", "2"), DECORATED.replace("@one", "@one  # mine")),
        (DECORATED, DECORATED.replace("1", "2"), DECORATED.replace("@two", "# mine\n@two")),
        (DECORATED, DECORATED.replace("1", "2"), DECORATED.replace("def", "# mine\ndef")),
        (CLASS, CLASS.replace("a = 1", "a = 2"), CLASS.replace("C:", "C:  # mine")),
        (CLASS, CLASS.replace("a = 1", "a = 2"), CLASS.replace("a = 1", "a = 1  # mine")),
        (CLASS, CLASS.replace("a = 1", "a = 2"), CLASS.replace("return 1", "return 1  # mine")),
        (CLASS, CLASS.replace("a = 1", "a = 2"), CLASS.replace("    def", "    # mine\n    def")),
    ],
)
def test_a_comment_inside_stops_the_run(world: World, old: str, new: str, changed: str) -> None:
    start(world, f"import os\n\n\n{changed}\n", old)
    assert [entry.state for entry in status(world.root) or ()] == ["ok"]
    assert run(world, old) == ()  # not until the generator changes it
    assert stopped(world, new)[0] == [f"The update would {NO_RECORD}# mine"]
    kept = world.read("m.py")
    (warning,) = run(world, new, on_hand_edit="keep")
    assert warning.startswith("kept your changes to m.py: ")
    assert world.read("m.py") == kept
    assert [entry.state for entry in status(world.root) or ()] == ["ok"]
    stopped(world, new)
    assert run(world, new, on_hand_edit="overwrite") == ()
    assert world.read("m.py") == f"import os\n\n\n{new}\n"


def test_a_method(world: World) -> None:
    anchor = Class("K")
    world.write("m.py", "class K:\n    x = 1\n")
    world.run(code("# gen\n" + g(), anchor))
    world.write("m.py", world.read("m.py").replace("return 1", "return 1  # mine"))
    assert stopped(world, code("# gen 2\n" + g(2), anchor))[0]
    world.write("m.py", world.read("m.py").replace("  # mine", ""))
    run(world, code("# gen 2\n" + g(2), anchor))
    assert world.read("m.py") == (
        "class K:\n    x = 1\n\n    # gen 2\n    def g():\n        return 2\n"
    )
    run(world, code("# gen 3\n" + g(2, "# in"), anchor, position="start"))


@pytest.mark.parametrize(
    ("old", "there", "new", "lost"),
    [
        ("# note", "# note", "# note", None),
        ("# note", "# note", "# better note", None),
        ("# note", "# note", "", None),
        ("# note", "# note\n    # mine", "# note", "# mine"),
        ("# note", "# my note", "# note", "# my note"),
        ("# note", "", "# note", None),
        ("", "# mine", "# mine", None),
        ("# noqa", "# noqa\n    # noqa", "# noqa", "# noqa"),
        ("# noqa", "# noqa\n    # noqa", "# noqa\n    # noqa", None),
        ("#note", "# note", "# better", None),  # a formatter
        ("# a\n    # b", "# a\n    # x\n    # b\n    # y", "", "# x, # y"),
    ],
)
def test_whose_comment_it_is(
    world: World, old: str, there: str, new: str, lost: str | None
) -> None:
    start(world, g(1, there) + "\n", g(1, old))
    if lost is None:
        run(world, g(2, new))
        assert world.read("m.py") == g(2, new) + "\n"
        assert recorded(world) == g(2, new)
    else:
        would, _ = stopped(world, g(2, new))
        assert would == [f"The update would {NO_RECORD}{one}" for one in lost.split(", ")]


def test_a_definition_that_was_there_before(world: World) -> None:
    world.write("m.py", g(1, "# all mine") + "\n")
    run(world, g(1, "# note"))
    assert world.read("m.py") == g(1, "# all mine") + "\n"
    assert stopped(world, g(2, "# note"))[0] == [f"The update would {NO_RECORD}# all mine"]


def test_the_code_was_changed_too(world: World) -> None:
    start(world, g(5, "# mine") + "\n", g())
    would, hint = stopped(world, g(2))
    assert would == [f"The update would also {NO_RECORD}# mine"]
    assert "put the comment back" not in hint
    assert hint.endswith("or --keep to leave it as it is.")


def test_other_runs_know_the_comment(world: World) -> None:
    # Two setups: the first one's comment is joinwright's for the second one, too.
    world.write("m.py", "")
    world.run(code(g(1, "# a")), options={"name": "a"})
    world.run(code(g(1, "# b")), options={"name": "b"})
    assert world.read("m.py") == g(1, "# a") + "\n"
    with pytest.raises(ConflictError, match="set it") as error:  # without identity=
        world.run(code(g(2, "# b")), options={"name": "b"})
    assert "drop" not in str(error.value)
    world.run(code(g(2, "# b")), on_hand_edit="overwrite", options={"name": "b"})
    assert world.read("m.py") == g(2, "# b") + "\n"


@pytest.mark.parametrize("both", [False, True])
def test_another_generators_definition(world: World, both: bool) -> None:
    region = "\n    # BEGIN joinwright:x\n    # END joinwright:x"
    start(world, g(1, "# mine" + region) + "\n", g(), gen="other")
    if both:
        world.run(code(g()))
    with pytest.raises(ConflictError) as error:
        world.run(code(g(2)))
    assert not isinstance(error.value, HandEditError)
    assert f"--overwrite would {NO_RECORD}# mine" in str(error.value)
    assert "--overwrite would drop the region 'x'." in str(error.value)
    world.run(code(g(2)), on_hand_edit="overwrite")
    assert world.read("m.py") == g(2) + "\n"


# --- following the hint ---------------------------------------------------------------------


@pytest.mark.parametrize("above", ["", "# gen"])
@pytest.mark.parametrize("decorator", ["", "@staticmethod"])
def test_moving_the_comment_above(world: World, above: str, decorator: str) -> None:
    def version(number: int) -> str:
        top = f"{above} {number}" if above else ""
        return "\n".join(line for line in (top, decorator, g(number)) if line)

    mine = ("def g", "# mine\ndef g") if decorator else ("():", "():  # mine")
    start(world, version(1).replace(*mine) + "\n", version(1))
    _, hint = stopped(world, version(2))
    place = "function 'g'"
    if above and decorator:
        place += ", its decorators and any comment right above those"
    elif decorator:
        place += " and its decorators"
    elif above:
        place += " and the comment right above it"
    assert f"move it above {place}, and run again" in hint
    world.write("m.py", f"# mine\n{version(1)}\n")
    for number in (2, 3):
        run(world, version(number))
        assert world.read("m.py") == f"# mine\n{version(number)}\n"


@pytest.mark.parametrize("comment", ["# noqa: F841", "# type: ignore"])
def test_putting_the_comment_back(world: World, comment: str) -> None:
    for old, new, mine in [
        (g(), g(2), ("def g():", f"def g():  {comment}")),
        (DECORATED, DECORATED.replace("1", "2"), ("def g", f"{comment}\ndef g")),
    ]:
        (world.root / ".joinwright/manifest.toml").unlink(missing_ok=True)
        start(world, old.replace(*mine) + "\n", old)
        _, hint = stopped(world, new)
        assert "- run with --overwrite, and then put the comment back where it belongs, or" in hint
        run(world, new, on_hand_edit="overwrite")
        text = world.read("m.py").replace(*mine)
        world.write("m.py", text)
        run(world, new)
        assert world.read("m.py") == text


def test_several_in_the_way(world: World) -> None:
    two = "def h():\n    return 1"
    start(world, f"{g(1, '# x')}\n\n\n{two}  # y\n    # z\n", g(), two)
    would, hint = stopped(world, g(2), two.replace("1", "2"))
    assert would == [f"The update would {NO_RECORD}{comment}" for comment in ("# x", "# y", "# z")]
    assert "put the comments back where they belong" in hint
    assert hint.count("To have the update") == 1
    where = "above the one they're in (function 'g'; function 'h'), and run again."
    assert f"- if they aren't about one line, as # noqa is, move them {where}\n" in hint
    assert hint.endswith("--overwrite replaces everything listed above.")


# --- regions in it --------------------------------------------------------------------------

A = "class A:\n{}    def f(self):\n        return {}"


@pytest.mark.parametrize("content", ["", "# only a comment", "x = 1"])
def test_a_region_in_a_class(world: World, content: str) -> None:
    markers = "    # BEGIN joinwright:x\n    # END joinwright:x\n\n"
    fill = [ops.ReplaceRegion("m.py", "x", content)] if content else []
    start(world, A.format(markers, 1) + "\n", A.format("", 1), gen="demo")
    world.run(*fill, gen="other")
    text = world.read("m.py")

    def demo(number: int, **settings: object) -> None:
        world.run(code(A.format("", number)), gen="demo", **settings)

    with pytest.raises(HandEditError) as error:
        demo(2)
    by = ", which other fills" if content else ""
    assert f"    The update would drop the region 'x'{by}.\n" in str(error.value)
    assert "no record of" not in str(error.value)
    hint = error.value.hint or ""
    assert "above class" not in hint
    demo(2, on_hand_edit="overwrite")
    assert world.read("m.py") == A.format("", 2) + "\n"
    world.write("m.py", text.replace("return 1", "return 2"))
    if content == "x = 1":  # there's no way to have both
        assert "demo generates all of class 'A', so a region with code in it stops" in hint
        assert "put the region back" not in hint
        with pytest.raises(HandEditError, match="region 'x'"):
            demo(2)
    else:
        assert "and then put the region back in class 'A', with its markers" in hint
        demo(2)
        assert not world.run(*fill, gen="other").warnings
        assert world.read("m.py") == text.replace("return 1", "return 2")


def test_regions_that_the_generator_wrote(world: World) -> None:
    def version(number: int) -> str:
        return A.format("    # BEGIN joinwright:x\n    # END joinwright:x\n\n", number)

    start(world, version(1) + "\n", version(1))
    run(world, version(2))
    region = ops.ReplaceRegion("m.py", "x", "# filled")
    world.run(region, gen="other")
    world.run(ops.ReplaceRegion("m.py", "x", "# filled"), gen="third")
    text = world.read("m.py").replace(
        "x\n\n", "x\n\n    # BEGIN joinwright:y\n    # END joinwright:y\n"
    )
    world.write("m.py", text)
    would, hint = stopped(world, version(3))
    assert would == [
        "The update would drop the region 'x', which other and third fill.",
        "The update would drop the region 'y'.",
    ]
    assert "put the regions back in class 'A', with their markers" in hint


@pytest.mark.parametrize("char", ["\f", "\v", "\x1c", "\x85", "\u2028", "\u2029", "\r"])
def test_a_region_below_a_string_with_a_line_break(world: World, char: str) -> None:
    def version(number: int) -> str:
        return f'class A:\n    s = """a{char}b"""\n\n' + A.format("", number).partition("\n")[2]

    region = "    # BEGIN joinwright:x\n    # only a comment\n    # END joinwright:x\n\n"
    changed = version(1).replace("    def", f"{region}    def")
    start(world, changed + "\n", version(1))
    would, hint = stopped(world, version(2))
    assert would == ["The update would drop the region 'x'."]
    assert "put the region back in class 'A'" in hint
    assert "above class" not in hint


# --- a change of only comments --------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (g(), g(1, "# noqa")),
        (g(1, "# a"), g(1, "# b")),
        (g(1, "# a"), g(1)),
        (g(1, "", "# a"), g(1, "", "# b")),
        (g(1, "", "# a"), g()),
        (g(), g(1, "", "# b")),
        (g(1, "", "", "# a"), g(1, "", "", "# b")),
        ("x = 1  # a", "x = 1  # b"),
        ("x = 1", "x = 1  # b"),
        ("x = 1  # a", "x = 1"),
        ("# a\nf(\n    1,  # a\n)", "# b\nf(\n    1,  # b\n)"),
    ],
)
@pytest.mark.parametrize("top", ["", "# mine\n"])
def test_only_the_generators_comments_changed(world: World, old: str, new: str, top: str) -> None:
    start(world, f"{top}{old}\n", old)
    run(world, new)
    assert world.read("m.py") == f"{top}{new}\n"
    assert recorded(world) == new
    world.run()
    world.prune()
    assert world.read("m.py").strip() == top.strip()


@pytest.mark.parametrize(
    "there",
    [
        g(1, "# a\n    # mine", "# top"),
        g(1, "# x", "# top"),
        g(1, "", "# top"),
        g(1, "# a", "# my top"),
        g(1, "# a", "# top\n# mine"),
        g(1, "# a"),
        g(1, "# a", "# top", "# mine"),
    ],
)
def test_other_comments_are_left_alone(world: World, there: str) -> None:
    old = g(1, "# a", "# top")
    start(world, f"{there}\n", old)
    for note in ("# b", "# c"):
        assert run(world, g(1, note, "# new top")) == ()
        assert world.read("m.py") == f"{there}\n"
        assert recorded(world) == old
    assert not world.run(code(g(1, "# c")), on_hand_edit="overwrite").has_changes


@pytest.mark.parametrize(
    "there", ["x = 1  # mine", "x = 1", "# a\nx = 1  # mine\ny = 1\nx = 1  # a"]
)
def test_a_statement_is_left_alone(world: World, there: str) -> None:
    start(world, f"{there}\n", "x = 1  # a")
    assert run(world, "x = 1  # b") == ()
    assert world.read("m.py") == f"{there}\n"
    assert recorded(world) == "x = 1  # a"


def test_a_statement_that_shares_its_line(world: World) -> None:
    start(world, "x = 1; y = 2  # a\n", "x = 1  # a")
    assert run(world, "x = 1  # b") == ()
    assert world.read("m.py") == "x = 1; y = 2  # a\n"


@pytest.mark.parametrize("old", ["if a:\n    x = 1  # a", "x = 1  # a\ny = 1", "x = 1; y = 1  # a"])
def test_blocks_and_several_statements_are_left_alone(world: World, old: str) -> None:
    start(world, f"{old}\n", old)
    assert run(world, old.replace("# a", "# b")) == ()
    assert world.read("m.py") == f"{old}\n"
    assert recorded(world) == old
    assert no_longer(world.run())  # it's still known


def test_another_generator_has_it_too(world: World) -> None:
    for old, new in [(g(1, "# a"), g(1, "# b")), ("x = 1  # a", "x = 1  # b")]:
        start(world, f"{old}\n", old)
        world.run(code(old), gen="other")
        run(world, new)
        assert world.read("m.py") == f"{old}\n"
        (world.root / ".joinwright/manifest.toml").unlink()


def test_setups_dont_take_turns(world: World) -> None:
    def setup(name: str, text: str) -> bool:
        return world.run(code(text), options={"name": name}).has_changes

    world.write("m.py", "")
    for old, new in [(g(1, "# {}"), g(1, "# new {}")), ("x = 1  # {}", "x = 1  # new {}")]:
        assert setup("a", old.format("a"))
        assert not setup("b", old.format("b"))
        assert setup("a", new.format("a"))
        for _ in range(2):
            assert not setup("b", new.format("b"))
            assert not setup("a", new.format("a"))
        # The same comment from both is written once.
        assert setup("a", new.format("x"))
        assert not setup("b", new.format("x"))


def test_a_statement_that_the_plan_has_twice(world: World) -> None:
    start(world, "x = 1  # a\n", "x = 1  # a", "x = 1  # b")
    run(world, "x = 1  # a", "x = 1  # b")
    run(world, "x = 1  # a", "x = 1  # c")
    assert world.read("m.py") == "x = 1  # a\n"


# --- the same change by hand ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("there", "written", "lost"),
    [
        (g(2, "# old"), True, None),
        (g(2), True, None),  # someone deleted it, and an update writes it again
        (g(2, "# new"), True, None),
        (g(2, "# old\n    # mine"), False, "# mine"),
        (g(2, "# old", "", "# mine"), False, "# mine"),
        (g(2, "# old", "# my top"), True, None),
    ],
)
def test_the_same_code_by_hand(world: World, there: str, written: bool, lost: str | None) -> None:
    start(world, f"{there}\n", g(1, "# old", "# top" if "# my top" in there else ""))
    run(world, g(2, "# new"))
    if written:
        assert g(2, "# new") in world.read("m.py")
    else:
        assert world.read("m.py") == f"{there}\n"
        assert recorded(world) == g(2, "# old")  # neither "# new" nor "# mine"
    # Another update.
    if lost is None:
        run(world, g(3, "# newer"))
        assert g(3, "# newer") in world.read("m.py")
    else:
        assert stopped(world, g(3, "# newer"))[0] == [f"The update would {NO_RECORD}{lost}"]
        world.write("m.py", re.sub(r" *# mine", "", world.read("m.py")))
        run(world, g(3, "# newer"))


# What str.splitlines() takes for a line break. For the tokenizer, only "\r" is one.
@pytest.mark.parametrize("char", ["\f", "\v", "\x1c", "\x85", "\u2028", "\u2029", "\r"])
def test_the_same_code_by_hand_below_a_string_with_a_line_break(world: World, char: str) -> None:
    def version(number: int, note: str, mine: str = "") -> str:
        string = f'    s = """a{char}b"""\n'
        return f"def g():\n{string}    x = {number}\n{mine}    return x  # {note}"

    start(world, version(2, "old", "    # mine\n") + "\n", version(1, "old"))
    there = world.read("m.py")
    for _ in range(2):
        run(world, version(2, "new"))
        assert world.read("m.py") == there
        assert "# mine" not in recorded(world)
        assert "# new" not in recorded(world)
    assert stopped(world, version(3, "new"))[0] == [f"The update would {NO_RECORD}# mine"]


def test_the_same_code_by_hand_and_the_same_comments(world: World) -> None:
    start(world, g(2, "# mine") + "\n", g(1, "# a"))
    run(world, g(2, "# a"))
    assert world.read("m.py") == g(2, "# mine") + "\n"
    assert recorded(world) == g(2, "# a")


# --- above and at the end -------------------------------------------------------------------


def both(old: str, there: str, new: str, after: str, left: str) -> list[object]:
    """For a definition and for a statement."""
    return [
        pytest.param(kind, old, there, new, after, left, id=f"{old}-{there}-{new}-{kind}")
        for kind in ("def", "statement")
    ]


@pytest.mark.parametrize(
    ("kind", "old", "there", "new", "after", "left"),
    [
        *both("# a\n", "# a\n", "# b\n", "# b\n", ""),
        *both("# a\n", "# a\n", "", "", ""),
        *both("# a\n", "# m\n# a\n", "# b\n", "# m\n# b\n", "# m\n"),
        *both("# a\n", "# my a\n", "# b\n", "# my a\n", "# my a\n"),
        *both("# a\n", "# a\n# m\n", "# b\n", "# a\n# m\n", "# a\n# m\n"),
        *both("", "# m\n", "# b\n", "# m\n# b\n", "# m\n"),
        *both("", "# b\n", "# b\n", "# b\n", ""),
        *both("# a\n", "", "# b\n", "", ""),
        *both("# s\n\n# a\n", "# s\n\n# a\n", "# b\n", "# b\n", ""),
        # The generator's never goes between this and the code.
        *both("", "# pylint: disable-next=x\n", "# b\n", *["# pylint: disable-next=x\n"] * 2),
        *both("", "# m\n# noinspection X\n", "# b\n", *["# m\n# noinspection X\n"] * 2),
    ],
)
def test_the_comment_above(
    world: World, kind: str, old: str, there: str, new: str, after: str, left: str
) -> None:
    def version(number: int) -> str:
        return g(number) if kind == "def" else f"app = f({number})"

    start(world, f"{there}{version(1)}\n", old + version(1))
    run(world, new + version(2))
    assert world.read("m.py") == f"{after}{version(2)}\n"
    # What isn't in the file isn't recorded, so the next update does the same.
    if new not in after:
        assert new not in recorded(world)
    run(world, new + version(3))
    assert world.read("m.py") == f"{after}{version(3)}\n"
    world.run()
    world.prune()
    assert world.read("m.py") == left


def test_a_directive_that_goes(world: World) -> None:
    start(world, "# pylint: disable-next=x\n" + g() + "\n", g())
    run(world, g(1, "", "# docs"))
    assert "docs" not in world.read("m.py")
    world.write("m.py", g() + "\n")
    run(world, g(1, "", "# docs"))
    assert world.read("m.py") == g(1, "", "# docs") + "\n"


@pytest.mark.parametrize(
    ("old", "there", "new", "after"),
    [
        ("  # a", "  # a", "  # b", "  # b"),
        ("  # a", "  # a", "", ""),
        ("  # a", "  # m", "  # b", "  # m"),
        ("  # a", "", "  # b", ""),
        ("", "", "  # b", "  # b"),
        ("", "  # m", "  # b", "  # m"),
        ("", "  # b", "  # b", "  # b"),
    ],
)
def test_the_comment_at_the_end(world: World, old: str, there: str, new: str, after: str) -> None:
    start(world, f"app = f(1){there}\n", f"app = f(1){old}")
    for number in (2, 3):
        run(world, f"app = f({number}){new}")
        assert world.read("m.py") == f"app = f({number}){after}\n"


def test_prune_compares_comments_the_same_way(world: World) -> None:
    start(world, g(1, "# note", "# a b") + "\n", g(1, "#note", "#a  b"))
    world.run()
    world.prune()
    assert world.read("m.py").strip() == ""
    for text in (g(1, "# noqa\n    # noqa"), g(1, "# noqa", "", "# noqa")):
        start(world, text + "\n", g(1, "# noqa"))
        world.run()
        (left,) = world.prune().left
        assert left.reason == "it has comments that joinwright didn't write"
        (world.root / ".joinwright/manifest.toml").unlink()


# --- more cases ------------------------------------------------------------------------------


def test_projects_that_used_0_2_0(world: World) -> None:
    # Only the comment changed: 0.2.0 recorded the new one, and left the file.
    start(world, g(1, "# a") + "\n", g(1, "# a"))
    manifest = world.root / ".joinwright/manifest.toml"
    manifest.write_text(manifest.read_text().replace("# a", "# b"))
    assert "version = 1" in manifest.read_text()
    run(world, g(1, "# b"))
    run(world, g(1, "# c"))
    assert world.read("m.py") == g(1, "# a") + "\n"
    assert stopped(world, g(2, "# c"))[0] == [f"The update would {NO_RECORD}# a"]
    run(world, g(2, "# a"))  # it has the old one again
    run(world, g(3, "# c"))
    assert world.read("m.py") == g(3, "# c") + "\n"


@pytest.mark.parametrize("position", ["before", "after"])
def test_next_to_something(world: World, position: str) -> None:
    for anchor, base in [
        (Variable("z"), "z = 0\n"),
        (Variable("z", within=Class("K")), "class K:\n    z = 0\n"),
    ]:
        world.write("m.py", base)
        world.run(code(g(1, "# a"), anchor, position=position))  # type: ignore[arg-type]
        run(world, code(g(1, "# b"), anchor, position=position))  # type: ignore[arg-type]
        assert "# b" in world.read("m.py")
        world.write("m.py", world.read("m.py").replace("# b", "# mine"))
        stopped(world, code(g(2), anchor, position=position))  # type: ignore[arg-type]
        (world.root / ".joinwright/manifest.toml").unlink()


def test_a_directive_of_several_lines() -> None:
    now = Commented("x", ("// docs",), ("x",), ())
    for above, written in [
        (("/* eslint-disable-next-line a --", "   why */"), False),
        (("// eslint-disable-next-line a", "// about it"), True),
    ]:
        assert compare(Commented("x", above, ("x",), ()), None, now).above is written


def test_a_generator_whose_last_comment_isnt_inserted(world: World) -> None:
    start(world, "def g(): return 4  # mine\n", "def g(): return 3  # a\n# b")
    run(world, "def g(): return 4\n# c")
    assert world.read("m.py") == "def g(): return 4  # mine\n"


def test_overloads(world: World) -> None:
    other = "@overload\ndef g():  # theirs\n    ..."
    start(world, f"{other}\n\n\n{g(1, '# a')}\n", g(1, "# a"))
    run(world, g(1, "# b"))
    assert world.read("m.py") == f"{other}\n\n\n{g(1, '# b')}\n"
    run(world, g(2))
    assert world.read("m.py") == f"{other}\n\n\n{g(2)}\n"


def test_a_byte_order_mark_and_a_header(world: World) -> None:
    top = "\ufeff#!/usr/bin/env python\n# license\n\n"
    start(world, f"{top}{g(1, '', '# a')}\n", g(1, "", "# a"))
    run(world, g(2, "", "# b"))
    assert world.read("m.py") == f"{top}{g(2, '', '# b')}\n"


def test_it_moves_with_its_comments(world: World) -> None:
    start(world, f"# mine\n{g(1, '# a')}\n\n\nLIMIT = 5\n", g(1, "# a"))
    new = "def g(n=LIMIT):\n    # b\n    return n"
    (warning,) = run(world, new)
    assert "below LIMIT" in warning
    assert world.read("m.py") == f"LIMIT = 5\n\n\n# mine\n{new}\n"


PLAN = """
@dataclass
class Options:
    name: str = "a"


@generator("gen", options=Options, identity=("name",))
def gen(opts: Options, ctx: Context) -> Plan:
    return Plan([ops.InsertInto("m.py", Module(), {!r})])
"""


def test_another_setup_made_it(cli: Cli) -> None:
    cli.write("m.py", "")
    cli.generator(PLAN.format(g(1, "# gen")))
    cli("run gen --name a")
    cli.generator(PLAN.format(g(2)))
    cli.write("m.py", g(1, "# gen\n    # mine") + "\n")
    error = cli("run gen --name b", code=3)
    assert f"The update would {NO_RECORD}# mine" in error
    assert "# gen" not in error
    kept = cli("run gen --name b --keep")
    assert "kept your changes" in kept
    assert "last set by" not in kept
    assert "# mine" in cli.read("m.py")
    cli.write("m.py", g(1, "# gen") + "\n")
    assert "last set by" in cli("run gen --name b")
    assert cli.read("m.py") == g(2) + "\n"


def test_regenerate_and_its_check(cli: Cli) -> None:
    def generates(text: str) -> None:
        cli.generator(PLAN.format(text))

    cli.write("m.py", "")
    generates(g(1, "# a"))
    cli("run gen")
    generates(g(1, "# b"))
    assert cli("regenerate --check", code=1)
    cli("regenerate")
    assert cli.read("m.py") == g(1, "# b") + "\n"
    cli("regenerate --check")
    cli.write("m.py", g(1, "# b\n    # mine") + "\n")
    cli("regenerate --check")
    cli("status --check")
    generates(g(2, "# b"))
    assert f"The update would {NO_RECORD}# mine" in cli("regenerate --check", code=3)
    cli("regenerate --check --keep")
    cli("status --check")
    cli("regenerate --overwrite")
    assert cli.read("m.py") == g(2, "# b") + "\n"
