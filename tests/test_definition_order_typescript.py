"""An updated TypeScript definition moves below what it now needs, or the run stops (ADR-0034).

The files are run with Node, which reads TypeScript by leaving out the types.
"""

import itertools
import json
import os
import re
import shutil
import subprocess
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest

from joinwright import Operation, ops
from joinwright.anchors import Class, Function, Module, Variable
from joinwright.backends._typescript_order import typescript_in_order
from joinwright.errors import ConflictError

from . import test_definition_order as python
from .test_prune import World, world

__all__ = ["world"]  # the fixture

PATH = "m.ts"
G = "export const g = [1];"
G_LIMIT = "export const g = [LIMIT];"
LIMIT = "const LIMIT = 5;"
MARKED = "// BEGIN joinwright:r\n{}\n// END joinwright:r"


def code(text: str, anchor: Module | Class | Function | None = None) -> Operation:
    return python.code(text, anchor, PATH)


def before(world: World, text: str, *old: str | Operation) -> None:
    python.before(world, text, *old, path=PATH)


def update(world: World, *new: str | Operation) -> tuple[str, ...]:
    return python.update(world, *new, path=PATH)


def stopped(world: World, *new: str | Operation) -> tuple[str, str]:
    """Run the new version, which is a conflict; returns the message and the hint."""
    text = world.read(PATH)
    with pytest.raises(ConflictError) as error:
        world.run(*(op if isinstance(op, Operation) else code(op) for op in new))
    assert world.read(PATH) == text
    assert "can't be updated:" in str(error.value)
    return str(error.value), error.value.hint or ""


def moved(what: str, below: str, needs: str = "now needs") -> str:
    return f"moved {what} in m.ts below {below}, which it {needs}."


# Imports each file named on a line of its input, and prints what that exports or its error.
_MAIN = """
import { createInterface } from "node:readline";
const print = console.log;
console.log = () => {};
for await (const file of createInterface({ input: process.stdin })) {
  try {
    print(JSON.stringify([await import(file), ""]));
  } catch (error) {
    print(JSON.stringify([null, String(error)]));
  }
}
"""


class Node:
    """One Node process for all the tests, since starting it takes longer than the rest."""

    def __init__(self, command: str) -> None:
        self._process = subprocess.Popen(
            [command, "--no-warnings", "--input-type=module", "-e", _MAIN],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )

    def run(self, file: Path) -> tuple[object, str]:
        assert self._process.stdin and self._process.stdout
        self._process.stdin.write(f"{file.as_uri()}\n")
        self._process.stdin.flush()
        exports, error = json.loads(self._process.stdout.readline())
        return exports, error

    def close(self) -> None:
        self._process.communicate(timeout=10)


@pytest.fixture(scope="module", autouse=True)
def node() -> Iterator[None]:
    """Start Node, if it's new enough to run TypeScript. In CI it has to be."""
    command = shutil.which("node")
    if command is not None:
        ask = [command, "-p", "process.features.typescript"]
        done = subprocess.run(ask, capture_output=True, text=True, check=False)
        if done.stdout.strip() not in ("strip", "transform"):
            command = None
    assert command or "CI" not in os.environ, "the tests need Node 22.18 or later"
    NODE[:] = [Node(command)] if command else []
    yield
    for each in NODE:
        each.close()


NODE: list[Node] = []
_files = itertools.count()


def runs(text: str, root: Path) -> tuple[object, str]:
    """Run ``text`` with Node: what it exports, or the error."""
    if not NODE:
        pytest.skip("needs Node 22.18 or later")
    # Node can only leave types out, and an enum is more than a type.
    text = re.sub(
        r"enum (\w+) \{(.*?)\}",
        lambda m: f"const {m[1]} = {{{re.sub(r'(\w+) = ', r'\1: ', m[2])}}};",
        text,
    )
    file = root / f"run{next(_files)}.mts"  # Node reads a file once
    file.write_text(text, encoding="utf-8")
    return NODE[0].run(file)


def ran(world: World) -> object:
    """What the file exports."""
    exports, error = runs(world.read(PATH), world.root)
    assert not error, error
    return exports


# --- it moves -----------------------------------------------------------------------------


def test_it_moves_below_what_it_needs(world: World) -> None:
    world.write(PATH, 'import "node:fs";\n')
    world.run(code(G))
    assert update(world, LIMIT, G_LIMIT) == (moved("variable 'g'", "LIMIT"),)
    assert world.read(PATH) == f'import "node:fs";\n\n{LIMIT}\n{G_LIMIT}\n'
    assert ran(world) == {"g": [5]}
    world.run()  # it's still found by its name
    assert world.prune().changes


def test_without_the_move_node_fails(tmp_path: Path) -> None:
    _, error = runs(f"{G_LIMIT}\n{LIMIT}\n", tmp_path)
    assert "Cannot access 'LIMIT' before initialization" in error


F = "export const g = () => 1;"
C = "export class C {\n  a = 1;\n}"


@pytest.mark.parametrize(
    ("old", "new", "needed"),
    [
        (G, "export const g = { LIMIT };", LIMIT),
        (G, "export let g = LIMIT + 1;", LIMIT),
        (G, "export var g = `${LIMIT}`;", LIMIT),
        (G, "export const g = (LIMIT as number)!;", LIMIT),
        (G, "export const g = LIMIT satisfies number;", LIMIT),
        (G, "export const g = LIMIT.toFixed();", LIMIT),
        (G, "export const g = [1][LIMIT];", LIMIT),
        (G, "export const g = { [LIMIT]: 1 };", LIMIT),
        (G, "export const g = LIMIT(1);", "const LIMIT = (n: number) => n;"),
        (G, "export const g = new LIMIT();", "class LIMIT {}"),
        (G, "export const g = LIMIT.A;", "enum LIMIT { A = 1 }"),
        (G, "export const g = LIMIT;", "const { a: LIMIT, b = 2 } = { a: 1 };"),
        (G, "export const g = LIMIT;", "const [, LIMIT = 3] = [1];"),
        (G, "export const g = LIMIT;", "if (y) {\n  var LIMIT = 1;\n}"),
        (G, "export const g = LIMIT;", "for (var LIMIT of [1, 2]) {\n}"),
        (G, "export const g = LIMIT;", "let LIMIT: number;\nLIMIT = 3;"),
        (G, "export const g = LIMIT;", "let LIMIT: number;\n[LIMIT] = [3];"),
        (G, "export const g = typeof LIMIT;", "let LIMIT: number | undefined;"),
        (C, "export class C extends LIMIT {\n  a = 1;\n}", "class LIMIT {}"),
        (C, "export class C {\n  static a = LIMIT;\n}", LIMIT),
        (C, "export class C {\n  static {\n    const a = LIMIT;\n  }\n}", LIMIT),
        (C, "export class C {\n  [LIMIT] = 1;\n}", LIMIT),
        (C, "export class C {\n  [LIMIT]() {}\n}", LIMIT),
        (C, "export class C {\n  static [LIMIT] = 1;\n}", LIMIT),
        (C, "export class C {\n  static a = class {\n    static b = LIMIT;\n  };\n}", LIMIT),
        ("enum E { A = 1 }", "enum E { A = LIMIT }", LIMIT),
    ],
)
def test_what_counts(world: World, old: str, new: str, needed: str) -> None:
    before(world, f"{old}\n\nconst y = 1;\n{needed}\n", old)
    (warning,) = update(world, new)
    assert warning.startswith("moved ")
    text = world.read(PATH)
    assert text.index(needed) < text.index(new)
    ran(world)


@pytest.mark.parametrize(
    "new",
    [
        "@LIMIT\nexport class C {}",
        "export class C {\n  @LIMIT a = 1;\n}",
        "export class C {\n  @LIMIT() load() {}\n}",
        "export class C {\n  constructor(@Inject(LIMIT) private a: string) {}\n}",
    ],
)
def test_decorators(world: World, new: str) -> None:
    before(world, f"{C}\n\n{LIMIT}\n", C)
    assert update(world, new) == (moved("class 'C'", "LIMIT"),)


def test_a_namespace_is_added_next_to_another(world: World) -> None:
    old, new = (f"namespace N {{\n  export const a = {value};\n}}" for value in ("1", "LIMIT"))
    before(world, f"{old}\n\n{LIMIT}\n", old)
    assert update(world, new) == ()
    assert world.read(PATH) == f"{old}\n\n{LIMIT}\n\n{new}\n"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (F, "export const g = () => LIMIT;"),
        (F, "export const g = function () {\n  return LIMIT;\n};"),
        (F, "export const g = (a = LIMIT) => a;"),
        (F, "export function g() {\n  return LIMIT;\n}"),
        ("export function g() {}", "export const g = () => LIMIT;"),
        (G, "export const g = { run: () => LIMIT, go() { return LIMIT; } };"),
        ("export const g = class {};", "export const g = class {\n  a = LIMIT;\n};"),
        (G, "export const g: LIMIT = 1;"),
        (G, "export const g: typeof LIMIT = 5;"),
        (G, "export const g = 1 as unknown as typeof LIMIT;"),
        (G, "export const g = new Map<string, typeof LIMIT>();"),
        (G, "export const g = { LIMIT: 1 }.LIMIT;"),
        (G, "export const g = [1].map((LIMIT) => LIMIT);"),
        (G, "export const g = [1].map(({ a: LIMIT = 1 }: any) => LIMIT);"),
        (G, "export const g = [1].map(LIMIT => LIMIT);"),
        (G, "export const g = [1].map(function LIMIT() { return typeof LIMIT; });"),
        (G, "export const g = [1].map(() => { const LIMIT = 1; return LIMIT; });"),
        (G, "export const g = [1].map(() => { if (1) { var LIMIT = 1; } return LIMIT; });"),
        (G, "export const g = [1].map(() => { try { } catch (LIMIT) { return LIMIT; } });"),
        (G, "export const g = [1].map(() => { for (const LIMIT of [1]) return LIMIT; });"),
        ("export function g() {}", "export function g(a = LIMIT) {\n  return a;\n}"),
        ("export function* g() {}", "export function* g() {\n  yield LIMIT;\n}"),
        ("interface I {}", "interface I { a: typeof LIMIT }"),
        ("type T = 1;", "type T = typeof LIMIT;"),
        (C, "export class C {\n  a = LIMIT;\n}"),
        (C, "export class C {\n  load(a = LIMIT) { return LIMIT; }\n}"),
        (C, "export class C {\n  static load = () => LIMIT;\n}"),
        (C, "export class C implements LIMIT {\n  static a: LIMIT;\n}"),
        (C, "export class C<T extends LIMIT> {\n  b?: T;\n}"),
        (C, "export class C {\n  static { const LIMIT = 1; const a = LIMIT; }\n}"),
    ],
)
def test_what_doesnt_count(world: World, old: str, new: str) -> None:
    before(world, f"{old}\n\n{LIMIT}\n", old)
    assert update(world, new) == ()
    assert world.read(PATH) == f"{new}\n\n{LIMIT}\n"
    ran(world)


@pytest.mark.parametrize("name", ["LIMIT", '"LIMIT"'])
def test_a_member_of_the_enum_itself(world: World, name: str) -> None:
    before(world, f"enum E {{ A = 1 }}\n\n{LIMIT}\n", "enum E { A = 1 }")
    assert update(world, f"enum E {{ {name} = 1, B = LIMIT, C }}") == ()


@pytest.mark.parametrize(
    "below",
    [
        "function LIMIT() {\n  return 5;\n}",
        "export async function LIMIT() {}",
        "export default function LIMIT() {}",
        'import LIMIT from "node:fs";',
        'import * as LIMIT from "node:fs";',
        'import { readFileSync as LIMIT } from "node:fs";',
        "declare const LIMIT: number;",
        "export declare class LIMIT {}",
        "interface LIMIT {}",
        "type LIMIT = 1;",
    ],
)
def test_whats_there_from_the_start(world: World, below: str) -> None:
    before(world, f"{G}\n\n{below}\n", G)
    assert update(world, "export const g = [() => LIMIT, typeof LIMIT];") == ()
    ran(world)


@pytest.mark.parametrize(
    "inside",
    [
        "function f(LIMIT: number) {\n  return LIMIT;\n}",
        "function f() {\n  const LIMIT = 1;\n  var other = LIMIT;\n}",
        "const f = (LIMIT: number) => LIMIT;",
        "const f = (() => {\n  const LIMIT = 1;\n  return LIMIT;\n})();",
        "try {\n} catch (LIMIT) {\n  console.log(LIMIT);\n}",
        "try {\n} catch ({ LIMIT }: any) {\n  console.log(LIMIT);\n}",
        "for (const LIMIT of [1]) {\n  Math.abs(LIMIT);\n}",
        "for (let LIMIT = 0; LIMIT < 1; LIMIT++) {\n  Math.abs(LIMIT);\n}",
        "for (const [LIMIT] of [[1]]) {\n  Math.abs(LIMIT);\n}",
        "for (const LIMIT in {}) Math.abs(+LIMIT);",
        "{\n  const LIMIT = 1;\n}",
        "{\n  let LIMIT = 1;\n  LIMIT = 2;\n  LIMIT++;\n}",
        "if (1) {\n  class LIMIT {}\n}",
        "switch (1) {\n  case 1:\n    let LIMIT = 1;\n    LIMIT = 2;\n    break;\n  default:\n}",
        "class D {\n  LIMIT = 1;\n  static {\n    var LIMIT = 1;\n  }\n}",
        "const f = { LIMIT: 1 };",
    ],
)
def test_names_that_only_exist_inside(world: World, inside: str) -> None:
    """They aren't names of the file, so there's nothing for ``g`` to move below, and nothing
    that uses it or gives it a new value."""
    before(world, f"{G}\n\n{inside}\n", G)
    assert update(world, "export const g = [() => 1, typeof LIMIT];") == ()
    ran(world)
    for name in ("g", "SIZE"):
        between = inside.replace("LIMIT", name)
        before(world, f"const SIZE = 1;\n{G}\n\n{between}\n\n{LIMIT}\n", G)
        new = "export const g = [LIMIT, SIZE];"
        assert update(world, new) == (moved("variable 'g'", "LIMIT"),)
        assert ran(world) == {"g": [5, 1]}
        world.root.joinpath(PATH).unlink()
        shutil.rmtree(world.root / ".joinwright")


@pytest.mark.parametrize("path", ["m.d.ts", "m.d.mts"])
def test_a_file_of_types_has_no_order(world: World, path: str) -> None:
    python.before(world, f"{G}\n{LIMIT}\n", G, path=path)
    assert python.update(world, G_LIMIT, path=path) == ()


def test_jsx(world: World) -> None:
    old = "const page = <p>1</p>;"
    text = f"{old}\n\nconst menu = 1;\nconst Menu = () => <hr />;\nconst Side = {{ Bar: Menu }};\n"
    python.before(world, text, old, path="m.tsx")
    assert python.update(world, "const page = <menu a={() => Menu}>{1}</menu>;", path="m.tsx") == ()
    (warning,) = python.update(world, "const page = <menu><Menu /></menu>;", path="m.tsx")
    assert "below Menu" in warning
    (warning,) = python.update(world, "const page = <Side.Bar>{menu}</Side.Bar>;", path="m.tsx")
    assert "below Side" in warning


def test_below_the_first_that_has_a_value(world: World) -> None:
    text = f"{G}\nlet LIMIT: number;\nconst y = 1;\nLIMIT = 5;\nconst z = 1;\nLIMIT = 6;\n"
    before(world, text, G)
    update(world, G_LIMIT)
    assert ran(world) == {"g": [5]}


def test_a_value_thats_only_set_in_a_function(world: World) -> None:
    text = f"{G}\nlet LIMIT: number;\nfunction start() {{\n  LIMIT = 5;\n}}\n"
    before(world, text, G)
    update(world, G_LIMIT)
    assert world.read(PATH).startswith(f"let LIMIT: number;\n{G_LIMIT}\n")
    ran(world)


def test_nothing_new_changes_nothing(world: World) -> None:
    before(world, f"{G_LIMIT}\n{LIMIT}\n", G_LIMIT)
    assert update(world, "export const g = [LIMIT, 1];") == ()


def test_a_type_of_the_same_name(world: World) -> None:
    text = f"type g = typeof g;\n{G}\n{LIMIT}\n"
    before(world, text, G)
    assert update(world, G_LIMIT) == (moved("variable 'g'", "LIMIT"),)
    assert world.read(PATH) == f"type g = typeof g;\n{LIMIT}\n{G_LIMIT}\n"


def test_several_that_need_each_other_in_turn(world: World) -> None:
    olds = ["export const a = [1];", "export const b = [2];", G]
    before(world, "\n".join([*olds, LIMIT, ""]), *olds)
    update(world, "export const a = [LIMIT];", "export const b = [a];", G_LIMIT)
    assert ran(world) == {"a": [5], "b": [[5]], "g": [5]}


# --- the text -----------------------------------------------------------------------------


def test_blank_lines(world: World) -> None:
    old, new = "class C {\n  static a = 1;\n}", "class C {\n  static a = LIMIT;\n}"
    before(world, f"const x = 1;\n\n{old}\n\nconst y = 1;\n{LIMIT}\nconst z = 1;\n", old)
    update(world, new)
    assert world.read(PATH) == f"const x = 1;\n\nconst y = 1;\n{LIMIT}\n\n{new}\n\nconst z = 1;\n"


@pytest.mark.parametrize(
    ("above", "stays"),
    [
        ("// about g\n", ""),
        ("/**\n * About g.\n */\n", ""),
        ("// eslint-disable-next-line\n", ""),
        ("// @ts-expect-error\n", ""),
        ("// heading\n\n// about g\n", "// heading\n\n"),
        ("#!/usr/bin/env node\n// about g\n", "#!/usr/bin/env node\n"),
        ("// Copyright 2026\n", "// Copyright 2026\n"),
        ("#!/usr/bin/env node\n// SPDX: MIT\n", "#!/usr/bin/env node\n// SPDX: MIT\n"),
        ("// @ts-nocheck\n// about g\n", "// @ts-nocheck\n"),
        ("/* eslint-disable */\n// about g\n", "/* eslint-disable */\n"),
        ("const x = 1; // about x\n// about g\n", "const x = 1; // about x\n"),
        ("// BEGIN joinwright:r\n// END joinwright:r\n", None),
    ],
)
def test_comments_above(world: World, above: str, stays: str | None) -> None:
    before(world, f"{above}{G} // beside\n{LIMIT} // five\n", G)
    update(world, G_LIMIT)
    stays = above if stays is None else stays
    moves = above.removeprefix(stays)
    assert world.read(PATH) == f"{stays}{LIMIT} // five\n{moves}{G_LIMIT} // beside\n"


def test_without_semicolons(world: World) -> None:
    text = "const x = 1\n\nexport const g = [1]\n[1].map((i) => i)\nconst LIMIT = 5\n"
    world.write(PATH, text.replace("[1].map", ";[1].map"))
    world.run(code("export const g = [1]"))
    update(world, "export const g = [LIMIT]")
    assert world.read(PATH) == (
        "const x = 1\n\n;[1].map((i) => i)\nconst LIMIT = 5\nexport const g = [LIMIT]\n"
    )
    assert ran(world) == {"g": [5]}


def test_a_semicolon_that_the_move_makes_necessary(world: World) -> None:
    text = f"const x = Math.abs // of x\n{G}\n(1 + 1).toFixed()\nconst LIMIT = 5\n[1].at(0);\n"
    before(world, text.replace("\n[1]", ";\n[1]"), G)
    update(world, "export const g = [LIMIT]")
    assert world.read(PATH) == (
        "const x = Math.abs; // of x\n(1 + 1).toFixed()\nconst LIMIT = 5;\n"
        "export const g = [LIMIT];\n[1].at(0);\n"
    )
    assert ran(world) == {"g": [5]}


def test_without_a_line_break_at_the_end(world: World) -> None:
    before(world, f"{G}\n{LIMIT}", G)
    update(world, G_LIMIT)
    assert world.read(PATH) == f"{LIMIT}\n{G_LIMIT}"


def test_a_byte_order_mark_stays_first(world: World) -> None:
    before(world, f"\ufeff{G}\n{LIMIT}\n", G)
    update(world, G_LIMIT)
    assert world.read(PATH) == f"\ufeff{LIMIT}\n{G_LIMIT}\n"


def test_below_a_region(world: World) -> None:
    region = MARKED.format(LIMIT)
    before(world, f"{G}\n\n{region}\n\nconst z = 1;\n", G)
    update(world, G_LIMIT)
    assert world.read(PATH) == f"{region}\n{G_LIMIT}\n\nconst z = 1;\n"


# --- other code on the line ---------------------------------------------------------------


def test_what_it_needs_shares_a_line(world: World) -> None:
    before(world, f"{G}\n{LIMIT} const y = 1;\n", G)
    update(world, G_LIMIT)
    assert world.read(PATH) == f"{LIMIT} const y = 1;\n{G_LIMIT}\n"


@pytest.mark.parametrize("text", ["const x = 1; {}\n{}\n", "{} const x = 1;\n{}\n"])
def test_it_shares_a_line(world: World, text: str) -> None:
    before(world, text.format(G, LIMIT), G)
    message, hint = stopped(world, G_LIMIT)
    assert "It can't move there, since there's other code on its line." in message
    assert hint.startswith("Move variable 'LIMIT' above variable 'g' in m.ts and run again.")
    world.write(PATH, f"{LIMIT}\n{text.format(G, '')}")
    update(world, G_LIMIT)
    assert ran(world) == {"g": [5]}


def test_what_it_needs_is_next_to_the_brace(world: World) -> None:
    text = "function f() {\n  const g = [1];\n  const LIMIT = 5; }\n"
    before(world, text, code("const g = [1];", Function("f")))
    message, _ = stopped(world, code("const g = [LIMIT];", Function("f")))
    assert "since there's other code on the line of variable 'LIMIT'." in message


# --- in a function or class ---------------------------------------------------------------


def test_in_a_function(world: World) -> None:
    text = "export function f() {\n  const g = [1];\n  const LIMIT = 5;\n  return g;\n}\n"
    before(world, text, code("const g = [1];", Function("f")))
    update(world, code("const g = [LIMIT];", Function("f")))
    assert world.read(PATH) == (
        "export function f() {\n  const LIMIT = 5;\n  const g = [LIMIT];\n  return g;\n}\n"
    )


def test_what_a_function_needs_from_outside_is_there_when_its_called(world: World) -> None:
    text = f"function f() {{\n  const g = [1];\n}}\n\n{LIMIT}\n"
    before(world, text, code("const g = [1];", Function("f")))
    assert update(world, code("const g = [LIMIT];", Function("f"))) == ()


@pytest.mark.parametrize(
    ("old", "new", "needed", "what", "name"),
    [
        ("static g = 1;", "static g = C.a + 1;", "static a = 5;", "static variable 'g'", "C.a"),
        ("static g = 1;", "static g = this.a + 1;", "static a = 5;", "static variable 'g'", "C.a"),
        ("g = 1;", "g = this.a + 1;", "a = 5;", "variable 'g'", "this.a"),
        ("g = 1;", "g = this.#a + 1;", "#a = 5;", "variable 'g'", "this.#a"),
    ],
)
def test_a_field_that_needs_another(
    world: World, old: str, new: str, needed: str, what: str, name: str
) -> None:
    text = "export class C {{\n  {}\n  {}\n\n  load() {{}}\n}}\nexport const n = {};\n"
    value = "C.g" if "static" in old else "new C().g"
    before(world, text.format(old, needed, value), code(old, Class("C")))
    assert update(world, code(new, Class("C"))) == (moved(what, name),)
    assert world.read(PATH) == text.format(needed, new, value)
    assert ran(world) == {"n": 6}


@pytest.mark.parametrize(
    ("new", "between"),
    [
        ("static g = this.a;", "static x = C.g;"),
        ("static g = this.a;", "static x = this.load();\n  static load() {\n    return C.g;\n  }"),
        ("static g = this.a;", "static load = () => C.g;\n  static x = C.load();"),
        ("static g = this.a;", "static x = new C();\n  constructor() {\n    C.g;\n  }"),
        ("static g = this.a;", "static {\n    C.g = 1;\n  }"),
        ("static g = this.a;", "static {\n    this.g++;\n  }"),
    ],
)
def test_in_the_way_in_a_class(world: World, new: str, between: str) -> None:
    text = f"class C {{\n  static g = 1;\n  {between}\n  static a = 5;\n}}\n"
    before(world, text, code("static g = 1;", Class("C")))
    message, hint = stopped(world, code(new, Class("C")))
    assert "static variable 'g' now needs C.a, which is defined below it." in message
    assert hint.startswith("Move static variable 'a' above static variable 'g' in m.ts")


def test_not_in_the_way_in_a_class(world: World) -> None:
    between = (
        "g = 2;\n  h = this.g;\n  static x = 1;\n  static load() {\n    return C.g;\n  }\n"
        "  static f = function (this: any) {\n    return this.g;\n  };\n"
        "  static o = Object({ m() { return this.g; } });\n"
        "  static I = class {\n    static y = this.x;\n  };"
    )
    text = f"class C {{\n  static g = 1;\n  {between}\n  static a = 5;\n}}\n"
    before(world, text, code("static g = 1;", Class("C")))
    assert len(update(world, code("static g = this.a;", Class("C")))) == 1


@pytest.mark.parametrize("new", ["static g = LIMIT;", "@LIMIT() g() {}"])
def test_in_a_class_above_it(world: World, new: str) -> None:
    old = "g() {}" if "@" in new else "static g = 1;"
    before(world, f"class C {{\n  {old}\n}}\n\n{LIMIT}\n", code(old, Class("C")))
    message, hint = stopped(world, code(new, Class("C")))
    assert "since it's in class 'C', which is above LIMIT." in message
    assert hint.startswith("Move variable 'LIMIT' above class 'C' in m.ts and run again.")


def test_a_field_of_an_instance_in_a_class_above_it(world: World) -> None:
    before(world, f"class C {{\n  g = 1;\n}}\n\n{LIMIT}\n", code("g = 1;", Class("C")))
    assert update(world, code("g = LIMIT;", Class("C"))) == ()


def test_a_class_in_a_variable(world: World) -> None:
    text = "const C = class D {\n  static g = 1;\n  static a = 5;\n};\n"
    before(world, text, code("static g = 1;", Class("C")))
    assert len(update(world, code("static g = D.a;", Class("C")))) == 1


# --- what's in the way --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("between", "reason"),
    [
        ("export const x = g[0];", "variable 'x', in between, uses g"),
        ("export const [x] = g; // mine", "export const [x] = g, in between, uses g"),
        ("export default g;", "export default g, in between, uses g"),
        ("class D {\n  static a = g;\n}", "class 'D', in between, uses g"),
        ("Object(g);", "Object(g), in between, uses g"),
        ('app.get("/", () => g[0]);', 'app.get("/", () => g[0]), in between, uses g'),
        ("(() => g)();", "(() => g)(), in between, uses g"),
        ("(function () { return g; }).call(1);", None),
        ("new Promise((done) => done(g));", "new Promise((done) => done(g)), in between, uses g"),
        ("String.raw`${() => g}`;", "String.raw`${() => g}`, in between, uses g"),
        ("if (g) {\n}", "if (g) {, in between, uses g"),
        ("{\n  const f = () => g;\n  f();\n}", "{, in between, uses g"),
        ("{\n  function f() { return g; }\n  f();\n}", "{, in between, uses g"),
        ("{\n  class D {\n    a = g;\n  }\n  new D();\n}", "{, in between, uses g"),
        (
            "{\n  const main = () => run();\n  function run() { return g; }\n  main();\n}",
            "{, in between, uses g",
        ),
        (
            "{\n  const run = () => g;\n  var main = () => run();\n}\nmain();",
            "main(), in between, uses main, which leads to g",
        ),
        ("namespace N {\n  export const a = g;\n}", "namespace N {, in between, uses g"),
        (
            "function main() {\n  return g;\n}\nmain();",
            "main(), in between, uses main, which leads to g",
        ),
        (
            "main();\nfunction main() {\n  run();\n}\nfunction run() {\n  g;\n}",
            "main(), in between, uses main, which leads to g through run",
        ),
        (
            "function a(n: number) {\n  if (n) b(n - 1);\n}\n"
            "function b(n: number) {\n  a(n), c();\n}\nfunction c() {\n  g;\n}\na(1);",
            "a(1), in between, uses a, which leads to g through b and c",
        ),
        (
            "class K {\n  f() {\n    return g;\n  }\n}\nnew K().f();",
            "new K().f(), in between, uses K, which leads to g",
        ),
        ("import N = g.at;", "import N = g.at, in between, uses g"),
        (
            "class K {\n  [key: string]: any;\n  a = g;\n}\nnew K();",
            "new K(), in between, uses K, which leads to g",
        ),
        (
            "const main = () => g;\nmain();",
            "main(), in between, uses main, which leads to g",
        ),
        (
            "let main: any;\nmain = () => g;\nmain();",
            "main(), in between, uses main, which leads to g",
        ),
        (
            "const api = {\n  load() { return g; },\n};\napi.load();",
            "api.load(), in between, uses api, which leads to g",
        ),
        (
            "namespace N {\n  export const f = () => g;\n}\nN.f();",
            "N.f(), in between, uses N, which leads to g",
        ),
        ("SIZE = 2;", "SIZE = 2, in between, gives SIZE a new value, and g needs that too"),
        ("SIZE++;", "SIZE++, in between, gives SIZE a new value, and g needs that too"),
        ("SIZE += 2;", "SIZE += 2, in between, gives SIZE a new value, and g needs that too"),
        (
            "[SIZE] = [2];",
            "[SIZE] = [2], in between, gives SIZE a new value, and g needs that too",
        ),
        (
            "({ a: SIZE = 3 } = {} as any);",
            "({ a: SIZE = 3 } = {} as any), in between, gives SIZE a new value, and g needs that"
            " too",
        ),
        (
            "for (SIZE of [2]);",
            "for (SIZE of [2]), in between, gives SIZE a new value, and g needs that too",
        ),
        (
            "if (1) {\n  SIZE = 2;\n}",
            "if (1) {, in between, gives SIZE a new value, and g needs that too",
        ),
    ],
)
def test_whats_in_the_way(world: World, between: str, reason: str | None) -> None:
    old, new = "export const g = [SIZE];", "export const g = [SIZE, LIMIT];"
    head = "let SIZE = 1;\nconst app: any = { get() {} };\n"
    before(world, f"{head}{old}\n\n{between}\n", old)
    message, hint = stopped(world, new, LIMIT)
    reason = reason or f"{between[:-1]}, in between, uses g"
    assert message == (
        "1 definition can't be updated:\n  m.ts: variable 'g' now needs LIMIT, which this run would"
        f" add below it. It can't move there, since {reason}.\nNothing was written."
    )
    assert hint == (
        "Put this above variable 'g' in m.ts and run again. --overwrite can't replace it.\n"
        "  const LIMIT = 5;\nIt has to be the same code, or the run still adds its own below. Only"
        " spacing, quotes, semicolons and comments can differ."
    )
    world.write(PATH, follow(world.read(PATH), hint))
    assert update(world, new, LIMIT) == ()
    if "namespace" not in between and "import" not in between:
        ran(world)


def test_the_new_value_of_the_definition_itself(world: World) -> None:
    before(world, f"export let g = 1;\ng = 2;\n{LIMIT}\n", "export let g = 1;")
    message, _ = stopped(world, "export let g = LIMIT;")
    assert "since g = 2, in between, gives g a new value." in message


@pytest.mark.parametrize(
    "between",
    [
        "function f() {\n  return g;\n}",
        "function f(g: number) {\n  return g;\n}\nf(1);",
        "export const h = [() => g];",
        "export { g as h };",
        "export type H = typeof g;",
        "let h: typeof g;",
        "declare const h: typeof g;",
        "class K {\n  a = g;\n  f() {\n    return g;\n  }\n}",
        "{\n  const main = () => g;\n}\nfunction main() {}\nmain();",
        "const o = { g: 1 };\no.g = 2;\no.g++;",
        "function f() {\n  SIZE = 2;\n}",
        "[1].map((g) => g);",
        "const OTHER = SIZE;",
        "{\n  const main = () => g;\n  const run = () => main();\n}",
        "namespace N {\n  export const f = () => g;\n}",
        "label: for (;;) break label;",
        "if (0) {\n  using g = null as any;\n  Object(g);\n}",
    ],
)
def test_whats_not_in_the_way(world: World, between: str) -> None:
    old, new = "export const g = [SIZE];", "export const g = [SIZE, LIMIT];"
    before(world, f"let SIZE = 1;\n{old}\n\n{between}\n", old)
    assert update(world, new, LIMIT) == (moved("variable 'g'", "LIMIT"),)
    if "using" not in between and "namespace" not in between:
        ran(world)


def test_two_that_need_each_other(world: World) -> None:
    before(world, "class A {}\n\nclass B {}\n", "class A {}", "class B {}")
    message, hint = stopped(world, "class A extends B {}", "class B extends A {}")
    assert "since class 'B' needs it too." in message
    assert hint.startswith("No order of the two works, since class 'B' needs class 'A' itself")


def test_in_a_region(world: World) -> None:
    before(world, f"{MARKED.format(G)}\n", G)
    message, hint = stopped(world, G_LIMIT, LIMIT)
    assert "since it's in the region 'r'." in message
    world.write(PATH, follow(world.read(PATH), hint))
    assert update(world, G_LIMIT, LIMIT) == ()
    assert ran(world) == {"g": [5]}


# --- following the hint -------------------------------------------------------------------


def follow(text: str, hint: str) -> str:
    """Do what the hint says: take the code from the message, and put it where that says."""
    if match := re.match(
        r"Put this above (.+?) in m\.ts(, remove .+? further down,)? and run again\..*?\n"
        r"((?:  .*\n|\n)+)It has to be the same",
        hint,
    ):
        where, clean, block = match.groups()
        parts = [textwrap.dedent(block)]
        for line in parts[0].splitlines() if clean else ():
            text = text.replace(f"\n{line}\n", "\n")
    else:
        match = re.match(
            r"Move (.+) above (.+?) in m\.ts(?:, in this order,)? and run again\.", hint
        )
        assert match, hint
        where = match[2]
        labels = re.split(r", (?!with)| and ", match[1].replace(", with its markers", ""))
        found = [_find(text, label) for label in labels]
        parts = [each[0] for each in found]
        for each in reversed(found):
            text = text[: each.start()] + text[each.end() :]
    at = _find(text, where).start()
    return text[:at] + "".join(parts) + text[at:]


def _find(text: str, label: str) -> re.Match[str]:
    """The lines that a label in a message means."""
    start = 0
    if line := re.search(r" \(line (\d+)\)$", label):
        start = len("".join(text.splitlines(keepends=True)[: int(line[1]) - 1]))
        label = label[: line.start()]
    if name := re.fullmatch(r"(?:static )?(\w+|the region) '(\w+)'", label):
        first = rf"(?:export )?(?:static |const |let |var |class |enum |function )+{name[2]}\b"
        if name[1] == "the region":
            first = rf"// BEGIN joinwright:{name[2]}\n(?:.*\n)*?// END"
    else:
        first = re.escape(label)
    # The rest of its lines are indented further, up to the one that closes it.
    pattern = re.compile(rf"^([ ]*){first}.*\n(?:(?:\1 .*\n)*\1[}}\])].*\n)?", re.MULTILINE)
    found = list(pattern.finditer(text, start))
    assert found, label
    return min(found, key=lambda each: len(each[1]))  # not one inside a block


PUT = "Put this above variable 'g' in m.ts"


@pytest.mark.parametrize(
    ("text", "new", "hint", "result"),
    [
        (f"{G}\n{{X}}\n", [LIMIT, G_LIMIT], f"{PUT} and", 5),
        (
            f"{G}\n{{X}}\n{LIMIT}\n",
            [G_LIMIT],
            "Move variable 'LIMIT' above variable 'g' in m.ts and",
            5,
        ),
        (
            f"{G}\n{{X}}\nclass LIMIT {{{{\n  static a = 5;\n}}}}\n",
            ["export const g = [LIMIT.a];"],
            "Move class 'LIMIT' above",
            5,
        ),
        (
            f"{G}\n{{X}}\nconst BASE = 5;\nconst LIMIT = BASE;\n",
            [G_LIMIT],
            "Move variable 'BASE' and variable 'LIMIT' above variable 'g' in m.ts, in this order,",
            5,
        ),
        (
            f"{G}\n{{X}}\nconst BASE = 5;\nfunction load() {{{{\n  return BASE;\n}}}}\n"
            "const LIMIT = load();\n",
            [G_LIMIT],
            "Move variable 'BASE' and variable 'LIMIT' above",
            5,
        ),
        (
            f"{G}\n{{X}}\nconst BASE = 5;\n",
            ["const LIMIT = BASE;", G_LIMIT],
            f"{PUT}, remove what's there of it further down, and",
            5,
        ),
        (f"{G}\n{{X}}\n", ["const OTHER = 6;\nconst LIMIT = 5;", G_LIMIT], f"{PUT} and", 5),
        (
            f"{G}\n{{X}}\nconst {{{{ LIMIT }}}} = {{{{ LIMIT: 5 }}}};\n",
            [G_LIMIT],
            "Move const { LIMIT } = { LIMIT: 5 } above",
            5,
        ),
        (
            f"{G}\n{{X}}\nlet LIMIT: number;\nLIMIT = 5;\n",
            [G_LIMIT],
            "Move variable 'LIMIT' and LIMIT = 5 above",
            5,
        ),
        (
            f"let LIMIT: number;\n{G}\n{{X}}\n",
            ["LIMIT = 5;", G_LIMIT],
            f"{PUT} and",
            5,
        ),
        (
            f"{G}\n{{X}}\nlet LIMIT = 5;\nLIMIT = 6;\n",
            [G_LIMIT],
            "Move variable 'LIMIT' and LIMIT = 6 above",
            6,
        ),
        (
            f"let LIMIT = 1;\n{G}\n{{X}}\nif (1) {{{{\n  LIMIT = 2;\n}}}}\n"
            "if (1) {{\n  LIMIT = 9;\n}}\n",
            [G_LIMIT],
            "Move if (1) { (line 4) and if (1) { (line 7) above variable 'g' in m.ts, in this",
            9,
        ),
        (
            f"{G}\n{{X}}\n// BEGIN joinwright:r\nconst BASE = 5;\n// END joinwright:r\n"
            "const LIMIT = BASE;\n",
            [G_LIMIT],
            "Move the region 'r', with its markers and variable 'LIMIT' above",
            5,
        ),
        (
            f"{G}\n{{X}}\n",
            [ops.ReplaceRegion(PATH, "r", f"{LIMIT}\n", position="end"), G_LIMIT],
            f"{PUT} and",
            5,
        ),
        (
            f"{G}\n{{X}}\n",
            [ops.AddImport(PATH, "node:path", ("sep",)), "export const g = [sep];"],
            "",
            "/",
        ),
    ],
)
def test_following_the_hint(
    world: World, text: str, new: list[str | Operation], hint: str, result: object
) -> None:
    text = text.format(X="export const x = g[0];")
    region = [ops.ReplaceRegion(PATH, "r", "const BASE = 5;\n")] if "BEGIN" in text else []
    before(world, text, G, *region)
    if hint:
        _, said = stopped(world, *new)
        assert said.startswith(hint)
        world.write(PATH, follow(text, said))
    assert update(world, *new) == ()
    exports = ran(world)
    assert isinstance(exports, dict)
    assert exports["x"] == result


@pytest.mark.parametrize("line", ["const LIMIT=5", "const LIMIT = (5);", "const LIMIT = 5; // x"])
def test_another_style_is_the_same_code(world: World, line: str) -> None:
    before(world, f"{line}\n{G}\nexport const x = g;\n", G)
    assert update(world, LIMIT, G_LIMIT) == ()
    ran(world)


def test_another_value_isnt(world: World) -> None:
    text = f"const LIMIT = 7;\n{G}\nexport const x = g;\n"
    before(world, text, G)
    # A file can't have two, so this comes first.
    with pytest.raises(ConflictError, match="the module already defines 'LIMIT', differently"):
        update(world, LIMIT, G_LIMIT)
    before(world, text.replace("const LIMIT", "let LIMIT"), G)
    _, hint = stopped(world, "LIMIT = 5;", G_LIMIT)
    assert hint.endswith("can differ. The variable 'LIMIT' above it isn't the same.")


@pytest.mark.parametrize(
    ("text", "user"),
    [
        ("export const page = LIMIT * 2;", "variable 'page'"),
        ("const f = () => LIMIT;\nexport const y = f();", "variable 'y'"),
        ("if (LIMIT) {\n}", "if (LIMIT) { (line 4)"),
    ],
)
def test_several_values_that_are_used_in_between(world: World, text: str, user: str) -> None:
    before(world, f"{G}\nexport const x = g;\nlet LIMIT = 5;\n{text}\nLIMIT = 6;\n", G)
    _, hint = stopped(world, G_LIMIT)
    assert hint == python.SEVERAL.format(user).replace("m.py", PATH).replace("function", "variable")


# --- what it may need ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "new",
    [
        "export const g = [1].map((i) => i * LIMIT);",
        "export const g = Object({ a: [() => LIMIT] });",
        "export const g = Object({ load() { return LIMIT; } });",
        "export const g = Object(class { a = LIMIT; });",
        "export const g = (() => ({ n: LIMIT }))();",
        "export const g = (async () => LIMIT)();",
        "export const g = new Promise((done) => done(LIMIT));",
        "export const g = [1].map(() => { const f = () => LIMIT; return f(); });",
        "export const g = [1].map((a, b = LIMIT) => b);",
        "export const g = [1].map(({ a = LIMIT }: any) => a);",
    ],
)
def test_a_function_thats_passed_to_a_call(world: World, new: str) -> None:
    before(world, f"{G}\n", G)
    assert update(world, LIMIT, new) == (moved("variable 'g'", "LIMIT", "may now need"),)
    ran(world)

    before(world, f"{G}\nexport const x = g;\n", G)
    assert update(world, LIMIT, new) == (
        "variable 'g' in m.ts may now need LIMIT, which is defined below it. It wasn't moved, since"
        " variable 'x', in between, uses g. If m.ts fails, move LIMIT above variable 'g'.",
    )
    assert world.read(PATH) == f"{new}\nexport const x = g;\n{LIMIT}\n"
    world.write(PATH, f"{LIMIT}\n{new}\nexport const x = g;\n")
    ran(world)


def test_what_it_may_have_needed_before(world: World) -> None:
    old = "export const g = [1].map((i) => i * LIMIT);"
    before(world, f"{old}\n{LIMIT}\n", old)
    assert update(world, old.replace("1", "2")) == ()


def test_schemas_that_refer_to_each_other(world: World) -> None:
    text = "const lazy = (f: any) => [f];\n{}\nexport const b = [a];\n"
    before(world, text.format("export const a = [1];"), "export const a = [1];")
    (warning,) = update(world, "export const a = lazy(() => b);")
    assert "may now need b" in warning
    assert "since variable 'b' needs it too." in warning
    ran(world)


def test_a_member_that_isnt_in_the_class_yet() -> None:
    op = code("static g = LIMIT;", Class("C"))
    assert isinstance(op, ops.InsertInto)
    after = f"class C {{\n  static g = LIMIT;\n}}\n{LIMIT}\n"
    assert typescript_in_order(f"{LIMIT}\n", after, [op]).text == after


def test_a_getter_and_its_setter(world: World) -> None:
    old = "get g() { return 1; }"
    text = f"class C {{\n  {old}\n  set g(a) {{}}\n}}\n{LIMIT}\n"
    before(world, text, code(old, Class("C")))
    message, _ = stopped(world, code("@LIMIT() get g() { return 1; }", Class("C")))
    assert "getter 'g' now needs LIMIT" in message


def test_next_to_a_statement(world: World) -> None:
    after = ops.InsertInto(PATH, Variable("g"), "export const x = g;", position="after")
    before(world, f"{G}\nexport const x = g;\n{LIMIT}\n", G, after)
    message, _ = stopped(world, G_LIMIT, after)
    assert "since variable 'x', in between, uses g." in message
