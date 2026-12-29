"""ADR-0037 in TypeScript: an update never drops a comment that joinwright has no record of."""

import re

import pytest

from joinwright import Operation, ops
from joinwright._status import status
from joinwright.anchors import Class, Function, Module, Variable
from joinwright.backends._python_cst import PythonBackend
from joinwright.backends._typescript import TypeScriptBackend
from joinwright.errors import ConflictError, HandEditError, PlanError

from .test_comments import NO_RECORD
from .test_prune import World, no_longer, world
from .test_repeat import Cli, cli

__all__ = ["cli", "world"]  # the fixtures

PATH = "m.tsx"
FIELDS = "class K {\n  z = 0;\n}\n"


def code(
    text: str, anchor: Module | Class | Function | Variable | None = None, **more: str
) -> Operation:
    return ops.InsertInto(PATH, anchor or Module(), text, **more)  # type: ignore[arg-type]


def g(value: int = 1, note: str = "", above: str = "", beside: str = "") -> str:
    """A version of a function, with the comments that are given."""
    body = f"  {note}\n" if note else ""
    top = f"{above}\n" if above else ""
    return f"{top}function g() {{\n{body}  return {value};\n}} {beside}".rstrip()


def start(world: World, text: str, *old: str | Operation, base: str = "", gen: str = "gen") -> None:
    """Run the first version, and then change the file to ``text``."""
    world.write(PATH, base)
    world.run(*(op if isinstance(op, Operation) else code(op) for op in old), gen=gen)
    world.write(PATH, text)


def run(world: World, *new: str | Operation, **settings: object) -> tuple[str, ...]:
    """Run a version that goes through. The second time, nothing changes."""
    plan = [op if isinstance(op, Operation) else code(op) for op in new]
    result = world.run(*plan, **settings)  # type: ignore[arg-type]
    again = world.run(*plan)
    assert not again.has_changes
    assert not again.manifest_updated
    assert not again.warnings
    return result.warnings


def stopped(world: World, *new: str | Operation) -> tuple[list[str], str]:
    """Run a version that stops; returns what it would drop, and the hint."""
    text, manifest = world.read(PATH), world.manifest
    with pytest.raises(HandEditError) as error:
        world.run(*(op if isinstance(op, Operation) else code(op) for op in new))
    assert world.read(PATH) == text
    assert world.manifest == manifest
    lines = [line.strip() for line in str(error.value).split("\n")]
    return [line for line in lines if "would" in line], error.value.hint or ""


def recorded(world: World) -> str:
    (edit,) = world.manifest.edits
    return edit.code or ""


def forget(world: World) -> None:
    (world.root / ".joinwright/manifest.toml").unlink()


# --- which comments are in the way ----------------------------------------------------------

CLASS = "@one\n@two()\nexport class C {\n  a = 1;\n\n  f() {\n    return 0;\n  }\n}"
OVERLOADS = "function g(a: 1): 1;\nfunction g(a: any) {\n  return a;\n}"
OBJECT = "export const g = {\n  a: 1,\n  b: [0],\n};"
JSX = "const g = () => (\n  <a b={1}>\n    {/* note */}\n    <b />\n  </a>\n);"


@pytest.mark.parametrize(
    ("old", "place"),
    [
        (g(), ("{\n", "{ // mine\n")),
        (g(), ("  return", "  // mine\n  return")),
        (g(), (";\n}", ";\n  // mine\n}")),
        (g(), ("return 1;", "return 1; // mine")),
        (g(), ("return 1", "return /* mine */ 1")),
        (g(), ("()", "(/* mine */)")),
        ("export " + g(), ("export", "export /* mine */")),
        (CLASS, ("@one", "@one // mine")),
        (CLASS, ("@two", "// mine\n@two")),
        (CLASS, ("export", "// mine\nexport")),
        (CLASS, ("C {", "C { // mine")),
        (CLASS, ("a = 1;", "a = 1; // mine")),
        (CLASS, ("  f()", "  /** mine */\n  f()")),
        (OVERLOADS, ("function g(a: any)", "// mine\nfunction g(a: any)")),
        (OBJECT, ("  b:", "  // mine\n  b:")),
        (OBJECT, ("a: 1,", "a: 1, // mine")),
        (OBJECT.replace("export const", "let"), ("[0]", "[/* mine */ 0]")),
        (OBJECT.replace("export const", "var"), ("};", "  // mine\n};")),
        ("const g = 1;", ("= 1", "= /* mine */ 1")),
        ("enum E {\n  A = 1,\n  B,\n}", ("A = 1,", "A = 1, // mine")),
        ("interface I {\n  a: 1;\n}", ("  a", "  /** mine */\n  a")),
        ("type T = {\n  a: 1;\n};", ("a: 1;", "a: 1; // mine")),
        ("type T =\n  | 1\n  | 0;", ("  | 0", "  // mine\n  | 0")),
        (JSX, ("/* note */", "/* mine */")),
        (JSX, ("<a b", "<a /* mine */ b")),
        (JSX, ("{1}", "{1 /* mine */}")),
    ],
)
def test_a_comment_inside_stops_the_run(world: World, old: str, place: tuple[str, str]) -> None:
    new = old.replace("1", "2")
    changed = old.replace(*place, 1)
    start(world, f"{changed}\n", old)
    assert [entry.state for entry in status(world.root) or ()] == ["ok"]
    assert run(world, old) == ()  # not until the generator changes it
    mine = "/** mine */" if "/**" in changed else "/* mine */" if "/*" in place[1] else "// mine"
    would, hint = stopped(world, new)
    assert would == [f"The update would {NO_RECORD}{mine}"]
    assert "as // @ts-expect-error is, move it above" in hint
    (warning,) = world.run(code(new), on_hand_edit="keep").warnings
    assert warning.startswith("kept your changes to m.tsx: ")
    assert world.read(PATH) == f"{changed}\n"
    stopped(world, new)
    assert run(world, new, on_hand_edit="overwrite") == ()
    assert world.read(PATH) == f"{new}\n"


@pytest.mark.parametrize(
    ("old", "place"),
    [
        ("f() {\n  return 1;\n}", ("return", "// mine\n    return")),
        ("static f = () => {\n  return 1;\n};", ("1;", "1; // mine")),
        ("get f() {\n  return 1;\n}", ("{\n    r", "{ // mine\n    r")),
        ("@one\nf = {\n  a: 1,\n};", ("@one", "@one // mine")),
        ("private f: number = 1;", ("number =", "number = // mine\n   ")),
    ],
)
def test_members_of_a_class(world: World, old: str, place: tuple[str, str]) -> None:
    anchor = Class("K")
    new = old.replace("1", "2")
    world.write(PATH, FIELDS)
    world.run(code(f"// gen\n{old}", anchor))
    before = world.read(PATH)
    assert place[0] in before
    world.write(PATH, before.replace(*place, 1))
    would, _ = stopped(world, code(f"// gen 2\n{new}", anchor))
    assert would == [f"The update would {NO_RECORD}// mine"]
    world.write(PATH, before)
    run(world, code(f"// gen 2\n{new}", anchor))
    assert world.read(PATH) == before.replace("1", "2").replace("// gen", "// gen 2")


@pytest.mark.parametrize(
    ("old", "there", "new", "lost"),
    [
        ("// note", "// note", "// better note", None),
        ("// note", "// note", "", None),
        ("// note", "// note\n  // mine", "// note", "// mine"),
        ("// note", "// my note", "// note", "// my note"),
        ("// note", "", "// note", None),
        ("", "// mine", "// mine", None),
        ("// a", "// a\n  // a", "// a", "// a"),
        ("// a", "// a\n  // a", "// a\n  // a", None),
        ("//note", "// note", "// better", None),  # a formatter
        ("/**\n * a\n */", "/**\n   * a\n   */", "", None),
        ("", "/**\n   * a\n   */", "", "/** * a */"),
        ("// a\n  // b", "// a\n  // x\n  // b\n  // y", "", "// x, // y"),
    ],
)
def test_whose_comment_it_is(
    world: World, old: str, there: str, new: str, lost: str | None
) -> None:
    start(world, g(1, there) + "\n", g(1, old))
    if lost is None:
        run(world, g(2, new))
        assert world.read(PATH) == g(2, new) + "\n"
        assert recorded(world) == g(2, new)
    else:
        would, _ = stopped(world, g(2, new))
        assert would == [f"The update would {NO_RECORD}{one}" for one in lost.split(", ")]


def test_a_comment_between_elements_is_code(world: World) -> None:
    start(world, JSX.replace("<b />", "{/* mine */}\n    <b />") + "\n", JSX)
    assert [entry.state for entry in status(world.root) or ()] == ["changed by hand"]
    would, hint = stopped(world, JSX.replace("1", "2"))
    assert would == [f"The update would also {NO_RECORD}/* mine */"]
    assert hint.endswith("or --keep to leave it as it is.")


def test_only_a_comment_in_jsx_changed(world: World) -> None:
    start(world, JSX + "\n", JSX)
    run(world, JSX.replace("note", "other"))
    assert world.read(PATH) == JSX.replace("note", "other") + "\n"


def test_a_definition_that_was_there_before(world: World) -> None:
    world.write(PATH, g(1, "// all mine") + "\n")
    run(world, g(1, "// note"))
    assert world.read(PATH) == g(1, "// all mine") + "\n"
    assert stopped(world, g(2, "// note"))[0] == [f"The update would {NO_RECORD}// all mine"]


def test_another_generators_definition(world: World) -> None:
    start(world, g(1, "// mine") + "\n", g(), gen="other")
    with pytest.raises(ConflictError) as error:
        world.run(code(g(2)))
    assert f"--overwrite would {NO_RECORD}// mine" in str(error.value)
    world.run(code(g(2)), on_hand_edit="overwrite")
    assert world.read(PATH) == g(2) + "\n"


def test_setups_dont_take_turns(world: World) -> None:
    def setup(name: str, text: str) -> bool:
        return world.run(code(text), options={"name": name}).has_changes

    world.write(PATH, "")
    for old in ("function g() {{\n  // {}\n}}", "const x = 1; // {}", "x = 1; // {}"):
        assert setup("a", old.format("a"))
        assert not setup("b", old.format("b"))
        assert setup("a", old.format("new a"))
        for _ in range(2):
            assert not setup("b", old.format("new b"))
            assert not setup("a", old.format("new a"))


# --- following the hint ---------------------------------------------------------------------


@pytest.mark.parametrize("above", ["", "// gen"])
@pytest.mark.parametrize("decorator", ["", "@one\n", "@one\nexport ", "export @one "])
def test_moving_the_comment_above(world: World, above: str, decorator: str) -> None:
    def version(number: int) -> str:
        top = f"{above} {number}\n" if above else ""
        return f"{top}{decorator}class A {{\n  a = {number};\n}}"

    start(world, version(1).replace("  a", "  // mine\n  a") + "\n", version(1))
    _, hint = stopped(world, version(2))
    place = "class 'A'"
    if above and decorator:
        place += ", its decorators and any comment right above those"
    elif decorator:
        place += " and its decorators"
    elif above:
        place += " and the comment right above it"
    assert f"move it above {place}, and run again" in hint
    world.write(PATH, f"// mine\n{version(1)}\n")
    for number in (2, 3):
        run(world, version(number))
        assert world.read(PATH) == f"// mine\n{version(number)}\n"


@pytest.mark.parametrize("comment", ["// @ts-expect-error", "// eslint-disable-next-line no-x"])
def test_putting_the_comment_back(world: World, comment: str) -> None:
    mine = ("  return", f"  {comment}\n  return")
    start(world, g().replace(*mine) + "\n", g())
    _, hint = stopped(world, g(2))
    assert "- run with --overwrite, and then put the comment back where it belongs, or" in hint
    run(world, g(2), on_hand_edit="overwrite")
    text = world.read(PATH).replace(*mine)
    world.write(PATH, text)
    run(world, g(2))
    assert world.read(PATH) == text


# --- regions in it --------------------------------------------------------------------------

A = "class A {{\n{}  f() {{\n    return {};\n  }}\n}}"


@pytest.mark.parametrize("content", ["", "// only a comment", "x = 1;"])
@pytest.mark.parametrize("text", ["", "  s = `a\u2028b\n`;\n"])
def test_a_region_in_a_class(world: World, content: str, text: str) -> None:
    markers = "  // BEGIN joinwright:x\n  // END joinwright:x\n\n"
    fill = [ops.ReplaceRegion(PATH, "x", content)] if content else []
    start(world, A.format(text + markers, 1) + "\n", A.format(text, 1), gen="demo")
    world.run(*fill, gen="other")
    before = world.read(PATH)

    def demo(number: int, **settings: object) -> None:
        world.run(code(A.format(text, number)), gen="demo", **settings)

    with pytest.raises(HandEditError) as error:
        demo(2)
    by = ", which other fills" if content else ""
    assert f"    The update would drop the region 'x'{by}.\n" in str(error.value)
    assert "no record of" not in str(error.value)
    hint = error.value.hint or ""
    assert "above class" not in hint
    demo(2, on_hand_edit="overwrite")
    assert world.read(PATH) == A.format(text, 2) + "\n"
    after = before.replace("return 1", "return 2")
    world.write(PATH, after)
    if content == "x = 1;":  # there's no way to have both
        assert "demo generates all of class 'A', so a region with code in it stops" in hint
        with pytest.raises(HandEditError, match="region 'x'"):
            demo(2)
    else:
        assert "and then put the region back in class 'A', with its markers" in hint
        demo(2)
        assert not world.run(*fill, gen="other").warnings
        assert world.read(PATH) == after


# --- a change of only comments --------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (g(), g(1, "// b")),
        (g(1, "// a"), g(1)),
        (g(1, "", "/** a */"), g(1, "", "/**\n * b\n * c\n */")),
        (g(1, "", "// a"), g()),
        (g(1, "", "", "// a"), g(1, "", "", "// b")),
        ("const x = 1; // a", "const x = 1; // b"),
        ("const x = 1;", "const x = 1; // b"),
        ("const x = 1 // a", "const x = 1"),
        ("const { a, b } = f(); // a", "const { a, b } = f(); // b"),
        ("const a = 1, b = 2; // a", "// b\nconst a = 1, b = 2;"),
        ("/* a */ const x = 1;", "/* b */ const x = 1;"),
        ("f(1); // a", "f(1); // b"),
        ("// a\nf(\n  1, // a\n);", "// b\nf(\n  1, // b\n);"),
    ],
)
@pytest.mark.parametrize("top", ["", "// mine\n"])
def test_only_the_generators_comments_changed(world: World, old: str, new: str, top: str) -> None:
    start(world, f"{top}{old}\n", old)
    run(world, new)
    assert world.read(PATH) == f"{top}{new}\n"
    assert recorded(world) == new
    if not new.startswith("/* b"):  # it shares its line
        world.run()
        world.prune()
        assert world.read(PATH).strip() == top.strip()


@pytest.mark.parametrize(
    "there",
    [
        g(1, "// a\n  // mine", "// top"),
        g(1, "// x", "// top"),
        g(1, "", "// top"),
        g(1, "// a", "// my top"),
        g(1, "// a", "// top\n// mine"),
        g(1, "// a"),
        g(1, "// a", "// top", "// mine"),
    ],
)
def test_other_comments_are_left_alone(world: World, there: str) -> None:
    old = g(1, "// a", "// top")
    start(world, f"{there}\n", old)
    for note in ("// b", "// c"):
        assert run(world, g(1, note, "// new top")) == ()
        assert world.read(PATH) == f"{there}\n"
        assert recorded(world) == old


@pytest.mark.parametrize(
    "old",
    [
        "if (a) {\n  b(); // a\n}",
        "for (const a of b) {\n  a(); // a\n}",
        "f(1); // a\ng(1);",
    ],
)
def test_blocks_and_several_statements_are_left_alone(world: World, old: str) -> None:
    start(world, f"{old}\n", old)
    assert run(world, old.replace("// a", "// b")) == ()
    assert world.read(PATH) == f"{old}\n"
    assert recorded(world) == old
    assert no_longer(world.run())  # it's still known


def test_a_static_block_is_left_alone(world: World) -> None:
    old = "static {\n  f(); // a\n}"
    world.write(PATH, FIELDS)
    world.run(code(old, Class("K")))
    text = world.read(PATH)
    run(world, code(old.replace("// a", "// b"), Class("K")))
    assert world.read(PATH) == text


def test_a_statement_that_is_there_twice(world: World) -> None:
    text = "f(1); // mine\ng();\nf(1); // a\n"
    start(world, text, "f(1); // a")
    assert run(world, "f(1); // b") == ()
    assert world.read(PATH) == text


# --- the same change by hand ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("there", "lost"),
    [
        (g(2, "// old"), None),
        (g(2), None),  # someone deleted it, and an update writes it again
        (g(2, "// old\n  // mine"), "// mine"),
        (g(2, "/* mine */ /* more */ // old"), "/* mine */, /* more */"),
        (g(2, "// old").replace("return 2", "return/* mine */2"), "/* mine */"),
        (g(2, "// old").replace("()", "(/*\nmine */)"), "/* mine */"),
        (g(2, "// old").replace("2;", "2; // mine"), "// mine"),
        (g(2, "// old", "// my top"), None),
    ],
)
def test_the_same_code_by_hand(world: World, there: str, lost: str | None) -> None:
    old = "// old"
    start(world, f"{there}\n", g(1, old))
    run(world, g(2, "// new"))
    if lost is None:
        assert g(2, "// new") in world.read(PATH)
        run(world, g(3, "// newer"))
        assert g(3, "// newer") in world.read(PATH)
        return
    assert world.read(PATH) == f"{there}\n"
    kept = recorded(world)
    assert "new" not in kept
    assert "mine" not in kept
    assert old in kept
    assert TypeScriptBackend().same_code(code(kept), code(g(2)))
    would, _ = stopped(world, g(3, "// newer"))
    assert would == [f"The update would {NO_RECORD}{one}" for one in lost.split(", ")]


def test_the_same_code_by_hand_and_the_same_comments(world: World) -> None:
    start(world, g(2, "// mine") + "\n", g(1, "// a"))
    run(world, g(2, "// a"))
    assert world.read(PATH) == g(2, "// mine") + "\n"
    assert recorded(world) == g(2, "// a")


# The parser only ends a comment at U+2028, and not a line.
@pytest.mark.parametrize("char", ["\f", "\v", "\x1c", "\x85", "\u2028", "\u2029"])
def test_a_string_with_a_line_break_in_a_class(world: World, char: str) -> None:
    def version(number: int, note: str, mine: str = "") -> str:
        string = f"  const s = `a{char}b\n    c\n`;\n"
        return f"f() {{\n{string}  const x = {number};\n{mine}  return x; // {note}\n}}"

    anchor = Class("K")
    world.write(PATH, FIELDS)
    world.run(code(version(1, "old"), anchor))
    there = world.read(PATH).replace("x = 1;", "x = 2;")
    there = there.replace("    return", "    // mine\n    return")
    world.write(PATH, there)
    for _ in range(2):
        run(world, code(version(2, "new"), anchor))
        assert world.read(PATH) == there
        assert recorded(world) == version(2, "old")
    would, _ = stopped(world, code(version(3, "new"), anchor))
    assert would == [f"The update would {NO_RECORD}// mine"]


# --- above and at the end -------------------------------------------------------------------

DIRECTIVES = ["// eslint-disable-next-line no-x", "// @ts-expect-error", "/* prettier-ignore */"]


@pytest.mark.parametrize(
    "what", ["function g() {{\n  return {};\n}}", "const g = {};", "g = f({});"]
)
@pytest.mark.parametrize(
    ("old", "there", "new", "after", "left"),
    [
        ("// a\n", "// a\n", "// b\n", "// b\n", ""),
        ("// a\n", "// a\n", "", "", ""),
        ("// a\n", "// m\n// a\n", "// b\n", "// m\n// b\n", "// m\n"),
        ("// a\n", "// my a\n", "// b\n", "// my a\n", "// my a\n"),
        ("// a\n", "// a\n// m\n", "// b\n", "// a\n// m\n", "// a\n// m\n"),
        ("", "// m\n", "// b\n", "// m\n// b\n", "// m\n"),
        ("", "// b\n", "// b\n", "// b\n", ""),
        ("// a\n", "", "// b\n", "", ""),
        ("/**\n * a\n */\n", "/**\n * a\n */\n", "/** b */\n", "/** b */\n", ""),
        ("// s\n\n// a\n", "// s\n\n// a\n", "// b\n", "// b\n", ""),
        ("/* a\u2028b */\n", "/* a\u2028b */\n", "/* c\u2028 */\n", "/* c\u2028 */\n", ""),
        *(("", f"{line}\n", "// b\n", f"{line}\n", f"{line}\n") for line in DIRECTIVES),
    ],
)
def test_the_comment_above(
    world: World, what: str, old: str, there: str, new: str, after: str, left: str
) -> None:
    start(world, f"{there}{what.format(1)}\n", old + what.format(1))
    for number in (2, 3):
        run(world, new + what.format(number))
        assert world.read(PATH) == f"{after}{what.format(number)}\n"
        if new not in after:
            assert new not in recorded(world)
    world.run()
    world.prune()
    assert world.read(PATH) == left


def test_a_directive_that_goes(world: World) -> None:
    start(world, f"// @ts-expect-error\n{g()}\n", g())
    run(world, g(1, "", "// docs"))
    assert "docs" not in world.read(PATH)
    world.write(PATH, g() + "\n")
    run(world, g(1, "", "// docs"))
    assert world.read(PATH) == g(1, "", "// docs") + "\n"


@pytest.mark.parametrize("what", ["const g = {};", "g = f({});", "function g() {{ return {}; }}"])
@pytest.mark.parametrize(
    ("old", "there", "new", "after"),
    [
        (" // a", " // a", " // b", " // b"),
        (" // a", " // a", "", ""),
        (" // a", " // m", " // b", " // m"),
        (" // a", "", " // b", ""),
        ("", "", " // b", " // b"),
        ("", " // m", " // b", " // m"),
        ("", "  // b", " // b", "  // b"),
        (" // 1", " // 1 // 0", " // 2", " // 1 // 0"),  # what 0.2.0 made of it
    ],
)
def test_the_comment_at_the_end(
    world: World, what: str, old: str, there: str, new: str, after: str
) -> None:
    start(world, f"{what.format(1)}{there}\nlast();\n", what.format(1) + old)
    for number in (2, 3):
        run(world, what.format(number) + new)
        assert world.read(PATH) == f"{what.format(number)}{after}\nlast();\n"


def test_the_end_changes_with_each_update(world: World) -> None:
    world.write(PATH, "")
    for number in (1, 2, 3):
        run(world, f"const g = {number}; // eol {number}")
        assert world.read(PATH) == f"const g = {number}; // eol {number}\n"


def test_replace_writes_the_end_once() -> None:
    def apply(source: str, text: str) -> str:
        return TypeScriptBackend().apply(source, ops.InsertInto(PATH, Module(), text, replace=True))

    assert apply("const g = 1;\n", "const g = 2; // b") == "const g = 2; // b\n"
    assert apply("const g = 1; // a\n", "const g = 2; // b") == "const g = 2; // a\n"
    assert apply("const g = 1; f();\n", "const g = 2; // b") == "const g = 2; f();\n"


@pytest.mark.parametrize(
    ("text", "after"),
    [
        ("class K { x = 1 }\n", "class K { x = 2; }\n"),
        ("class K { x = 1; y = 1 }\n", "class K { x = 2; y = 1 }\n"),
        ("class K { y = 1; x = 1; /* m */ z = 1 }\n", "class K { y = 1; x = 2; /* m */ z = 1 }\n"),
        ("class K { /* m */ x = 1\n}\n", "class K { /* m */ x = 2; // e\n}\n"),
        ("class K { // m\n  x = 1;\n}\n", "class K { // m\n  // b\n  x = 2; // e\n}\n"),
        (
            "class K {\n  y = 1; // m\n  x = 1\n}\n",
            "class K {\n  y = 1; // m\n  // b\n  x = 2; // e\n}\n",
        ),
        ("class K {\n  /* m */ x = 1;\n}\n", "class K {\n  /* m */\n  // b\n  x = 2; // e\n}\n"),
    ],
)
def test_other_code_on_the_line(world: World, text: str, after: str) -> None:
    # A comment to the end of the line would comment out what follows.
    start(world, text, code("x = 1;", Class("K")), base="class K {}\n")
    run(world, code("// b\nx = 2; // e", Class("K")))
    assert world.read(PATH) == after
    if "// b" not in after:
        assert "// b" not in recorded(world)
    if "// e" not in after:
        assert "// e" not in recorded(world)
    run(world, code("x = 3;", Class("K")))
    assert world.read(PATH) == re.sub(r" // e|  // b\n", "", after.replace("2", "3"))


def test_a_shared_line_that_has_the_comments(world: World) -> None:
    text = "class K { /* b */ x = 1 /* e */ }\n"
    start(world, text, code("x = 1;", Class("K")), base="class K {}\n")
    new = "/* b */\nx = 2; /* e */"
    run(world, code(new, Class("K")))
    assert world.read(PATH) == text.replace("1 /*", "2; /*")
    assert recorded(world) == new


# --- prune ----------------------------------------------------------------------------------


def test_prune_compares_comments_the_same_way(world: World) -> None:
    start(world, g(1, "// note", "// a b") + "\n", g(1, "//note", "//a  b"))
    world.run()
    world.prune()
    assert world.read(PATH).strip() == ""
    start(world, g(1, "// a\n  // a") + "\n", g(1, "// a"))
    world.run()
    (left,) = world.prune().left
    assert left.reason == "it has comments that joinwright didn't write"


@pytest.mark.parametrize("char", ["\f", "\x85", "\u2028", "\u2029"])
def test_prune_finds_a_comment_with_a_line_break(world: World, char: str) -> None:
    for old in (
        f"/* a{char}b */\nf(`{char}`);",
        f"/* a{char}b */\nconst x = '{char}'; /* {char} */",
    ):
        start(world, f"g();\n{old}\nh();\n", old)
        new = old.replace("a", "c").replace("f(", "f(1, ")
        world.run(code(new))
        world.run()
        world.prune()
        assert world.read(PATH) in ("g();\nh();\n", f"g();\n{old}\nh();\n")
        forget(world)


# --- more cases ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "top", ["\ufeff#!/usr/bin/env node\n// license\n\n", "#!/bin/x\n", "\ufeff"]
)
def test_a_byte_order_mark_and_a_header(world: World, top: str) -> None:
    start(world, f"{top}{g()}\n", g())
    run(world, g(2, "", "// b"))
    assert world.read(PATH) == f"{top}{g(2, '', '// b')}\n"
    world.write(PATH, world.read(PATH).replace("  return", "  // mine\n  return"))
    assert "above function 'g' and the comment right above it" in stopped(world, g(3))[1]


@pytest.mark.parametrize("position", ["before", "after"])
def test_next_to_something(world: World, position: str) -> None:
    anchor = Variable("z", within=Class("K"))
    world.write(PATH, FIELDS)
    for note in ("// a", "// b"):
        run(world, code(f"{note}\nx = 1;", anchor, position=position))
        assert note in world.read(PATH)
    world.write(PATH, world.read(PATH).replace("x = 1", "x = /* mine */ 1"))
    stopped(world, code("x = 2;", anchor, position=position))


def test_a_name_with_two_meanings(world: World) -> None:
    both = "interface A {\n  a: 1; // mine\n}\nclass A {}\n"
    start(world, both, "interface A {\n  a: 1;\n}")
    with pytest.raises((ConflictError, HandEditError)):
        world.run(code("class A {\n  b = 1;\n}"))
    assert world.read(PATH) == both


# --- a comment between any two tokens --------------------------------------------------------

LONG = "/* why this is here,\n   see #12 */"
# With `1` in each, which the new version changes, and whether it's a member of a class.
EVERYWHERE = [
    ("export default function g() {\n  return 1;\n}", False),
    ("export default class C {\n  static a = 1;\n}", False),
    ("export async function* g<T>(a: T, ...b: T[]): X<T> {\n  yield* f(a, 1);\n}", False),
    ("export abstract class C<T> extends B<T> implements I {\n  abstract f(): 1;\n}", False),
    ("export declare const g: 1;", False),
    ("export const enum E {\n  A = 1,\n  B,\n}", False),
    ("export interface I extends J {\n  readonly a?: 1;\n  (b: 0): void;\n}", False),
    ("export type T<K extends 0> = K extends 1 ? { [P in K]: `${P}` } : never;", False),
    ("export const g = async (a = 1): Promise<void> => {\n  await f(`a${a}b`, /x/g);\n};", False),
    ("let a = f(1) as unknown as X;", False),
    ("const g = () => (\n  <a b={1} {...c}>\n    text {d}\n  </a>\n);", False),
    ("@one\n@two()\nexport class C {\n  @three() a = 1;\n}", False),
    (OVERLOADS, False),
    ("constructor(a = 1) {\n  f(a);\n}", True),
    ("constructor(private readonly a = 1) {}", True),
    ("static async *g(a = 1) {}", True),
    ("get g(): number {\n  return 1;\n}", True),
    ("abstract g(a: 1): void;", True),
    ("g(a: 1): void;\ng(a: any) {}", True),
    ("@one()\nprivate readonly g: Foo<1> = new Foo(1);", True),
]


@pytest.mark.parametrize("comment", ["/* mine */", LONG, "// mine\n", "\n// mine\n"])
@pytest.mark.parametrize(("old", "member"), EVERYWHERE)
def test_a_comment_between_any_two_tokens(old: str, member: bool, comment: str) -> None:
    backend, anchor = TypeScriptBackend(), Class("K") if member else Module()
    before, after = ("abstract class K {\n", "\n}\n") if member else ("", "\n")
    first, new = code(old, anchor), code(old.replace("1", "2"), anchor)
    text = comment.strip()
    tried = 0
    for token in list(re.finditer(r"\w+|[^\w\s]", old))[1:]:
        there = old[: token.start()] + comment + old[token.start() :]
        try:
            same = backend.same_code(first, code(there, anchor))
        except PlanError:
            same = False
        if not same:  # not a comment there, or not valid
            continue
        tried += 1
        updated = backend.update(before + there + after, [first], new)
        assert updated is not None
        assert updated.decision.lost == (text,), there
        # Someone wrote the new version, with the comment: the manifest has only the code.
        by_hand = there.replace("1", "2").replace(text.replace("1", "2"), text)
        updated = backend.update(before + by_hand + after, [first], new)
        assert updated is not None
        assert updated.decision.same_code
        assert updated.left == new.code, there  # type: ignore[attr-defined]
    assert tried > 4


@pytest.mark.parametrize("more", ["", "// a normal one\n"])
@pytest.mark.parametrize(
    ("old", "place"),
    [
        ("export default function g() {\n  return 1;\n}", "default"),
        ("class A {\n  constructor(a = 1) {\n    f(a);\n  }\n}", "(a"),
        ("class A {\n  g(a: 1): void;\n  g(a: any) {}\n}", "(a: 1"),
        ("abstract class A {\n  abstract g(a: 1): void;\n}", "(a"),
        ("class A {\n  @one() private readonly x: Foo<1> = new Foo(1);\n}", "Foo(1)"),
    ],
)
def test_a_comment_of_several_lines(world: World, old: str, place: str, more: str) -> None:
    changed = old.replace(place, f"{LONG} {place}", 1)
    if more:
        changed = changed.replace("{\n", "{\n" + more, 1)
    start(world, f"{changed}\n", old)
    would, _ = stopped(world, old.replace("1", "2"))
    assert "why this is here" in "".join(would)
    assert ("// a normal one" in "".join(would)) == bool(more)
    # The same, when the code was changed by hand to the new version.
    new = old.replace("1", "2")
    by_hand = new.replace(place.replace("1", "2"), f"{LONG} {place.replace('1', '2')}", 1)
    world.write(PATH, f"{by_hand}\n")
    assert run(world, new) == ()
    assert world.read(PATH) == f"{by_hand}\n"
    assert recorded(world) == new
    would, _ = stopped(world, new.replace("2", "3"))
    assert "why this is here" in "".join(would)


@pytest.mark.parametrize("path", ["m.py", "m.ts"])
def test_an_error_while_comparing_isnt_ignored(
    world: World, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    old = "x = 1" if path == "m.py" else "const x = 1;"
    world.write(path, "")
    world.run(ops.InsertInto(path, Module(), old))
    text = world.read(path)

    def fails(*_: object) -> None:
        raise PlanError("a bug")

    monkeypatch.setattr(TypeScriptBackend if path == "m.ts" else PythonBackend, "update", fails)
    with pytest.raises(PlanError, match="a bug"):
        world.run(ops.InsertInto(path, Module(), old + ("  # b" if path == "m.py" else " // b")))
    assert world.read(path) == text


def test_recorded_code_that_was_changed_by_hand(world: World) -> None:
    start(world, "f(1); // a\n", "f(1); // a")
    manifest = world.root / ".joinwright/manifest.toml"
    manifest.write_text(manifest.read_text().replace("f(1);", "f(1;"))
    world.run(code("f(1); // b"))
    assert world.read(PATH) == "f(1); // a\n"


def test_a_statement_that_isnt_there() -> None:
    assert TypeScriptBackend().update("g();\n", [code("f(1);")], code("f(1); // b")) is None


def test_it_moves_with_its_comments(world: World) -> None:
    old, new = "// a\nconst g = 1; // e", "// b\nconst g = LIMIT; // f"
    start(world, f"// mine\n{old}\nconst LIMIT = 5;\n", old)
    (warning,) = run(world, new)
    assert "below LIMIT" in warning
    assert world.read(PATH) == f"const LIMIT = 5;\n// mine\n{new}\n"


def test_projects_that_used_0_2_0(world: World) -> None:
    start(world, g(1, "// a") + "\n", g(1, "// a"))
    manifest = world.root / ".joinwright/manifest.toml"
    manifest.write_text(manifest.read_text().replace("// a", "// b"))
    run(world, g(1, "// c"))
    assert world.read(PATH) == g(1, "// a") + "\n"
    assert stopped(world, g(2, "// c"))[0] == [f"The update would {NO_RECORD}// a"]


def test_a_comment_below_the_last_statement(world: World) -> None:
    # It's written with the code at first, and then left alone.
    world.write(PATH, "")
    for number in (1, 2, 3):
        run(world, f"const g = {number};\n// tail {number}")
        assert world.read(PATH) == f"const g = {number};\n// tail 1\n"


PLAN = """
@dataclass
class Options:
    name: str = "a"


@generator("gen", options=Options, identity=("name",))
def gen(opts: Options, ctx: Context) -> Plan:
    return Plan([ops.InsertInto("m.tsx", Module(), {!r})])
"""


def test_regenerate_and_its_check(cli: Cli) -> None:
    def generates(text: str) -> None:
        cli.generator(PLAN.format(text))

    cli.write(PATH, "")
    generates(g(1, "// a"))
    cli("run gen")
    generates(g(1, "// b"))
    assert cli("regenerate --check", code=1)
    cli("regenerate")
    assert cli.read(PATH) == g(1, "// b") + "\n"
    cli("regenerate --check")
    cli.write(PATH, g(1, "// b\n  // mine") + "\n")
    cli("regenerate --check")
    cli("status --check")
    generates(g(2, "// b"))
    assert f"The update would {NO_RECORD}// mine" in cli("regenerate --check", code=3)
    cli("regenerate --check --keep")
    cli("status --check")
    cli("regenerate --overwrite")
    assert cli.read(PATH) == g(2, "// b") + "\n"
