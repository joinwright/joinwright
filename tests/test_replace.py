"""A changed statement, import or requirement replaces the old one (ADR-0034)."""

import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from joinwright import Operation, ops
from joinwright._cli import main
from joinwright.anchors import Class, Function, Module, Variable
from joinwright.errors import ConflictError, HandEditError
from joinwright.testing import Project

from .test_prune import World, left, no_longer, world

__all__ = ["world"]  # the fixture

DEPS = "project.dependencies"


def code(
    text: str, path: str = "m.py", anchor: Module | Class | Function | None = None
) -> Operation:
    return ops.InsertInto(path, anchor or Module(), text)


def names(module: str, *wanted: str, path: str = "m.py") -> Operation:
    return ops.AddImport(path, module, wanted)


def dep(requirement: str, key: str = DEPS) -> Operation:
    return ops.AppendToArray("pyproject.toml", key, requirement)


# --- what's about the same thing ----------------------------------------------------------

SAME = [
    ("limiter = Limiter()", "limiter = Limiter(100)"),
    ("x = 1", "x: int = 2"),
    ("app.include_router(x)", 'app.include_router(x, prefix="/v1")'),
    ("setup()", "setup(debug=True)"),
    ("setup(debug=True)", "setup()"),
    ("f(a, b, k=1)", "f(a, k=2)"),
    ("a.b(1).c(x)", "a.b(1).c(x, 2)"),
]
SAME_TS = [
    ("app.use(x);", "app.use(x, { v: 1 });"),
    ("app.use();", "app.use(x);"),
    ("limit = make();", "limit = make(100);"),
    ("f<A>(x);", "f<A>(x, y);"),
    ("const limit = make();", "const limit = make(100);"),  # by its identity, as in 0.2.0
]
OTHER = [
    ("app.add_middleware(Cors)", "app.add_middleware(Metrics)"),
    ("register(app, users)", "register(app, billing)"),
    ("app.add_middleware(cls=Cors)", "app.add_middleware(cls=Metrics)"),
    ("setup(debug=False)", "setup(debug=True)"),
    ("f(a)", "f(k=1)"),
    ("f(a)", "g(a)"),
    ("f(a)", "x = f(a)"),
    ("x = 1", "y = 1"),
    ("x = y = 1", "x = y = 2"),
    ("x[0] = 1", "x[0] = 2"),
    ("await f(a)", "await f(a, 1)"),
    ("x = 1\ny = 1", "x = 1\ny = 2"),
    ("if debug:\n    app.add(Cors)", "if debug:\n    app.add(Metrics)"),
]
OTHER_TS = [
    ("app.use(cors);", "app.use(metrics);"),
    ("setup({ debug: false });", "setup({ debug: true });"),
    ("f<A>(x);", "f<B>(x, y);"),
    ("f(x);", "g(x, y);"),
    ("a.b = 1;", "a.b = 2;"),
    ("f(x);", "a = f(x);"),
    ("x++;", "x--;"),
    ("if (debug) { app.use(cors); }", "if (debug) { app.use(metrics); }"),
    ("f(x); g(x);", "f(x, 1); g(x);"),
]


@pytest.mark.parametrize(
    ("path", "old", "new"),
    [("m.py", *pair) for pair in SAME] + [("m.ts", *pair) for pair in SAME_TS],
)
def test_a_new_version_goes_where_the_old_one_was(
    world: World, path: str, old: str, new: str
) -> None:
    remark = "#" if path == "m.py" else "//"
    world.write(path, "first()\n")
    world.run(code(old, path))
    text = world.read(path).replace(old, f"{remark} above\n{old}  {remark} my note") + "last()\n"
    world.write(path, text)
    result = world.run(code(new, path))
    assert result.warnings == ()
    assert world.read(path) == text.replace(old, new)
    assert world.recorded == [new]
    assert not world.run(code(new, path)).manifest_updated
    world.run()
    assert left(world.prune()) == []
    assert world.read(path) == text.replace(f"{old}  {remark} my note\n", "")


@pytest.mark.parametrize(
    ("path", "old", "new"),
    [("m.py", *pair) for pair in OTHER] + [("m.ts", *pair) for pair in OTHER_TS],
)
def test_anything_else_goes_next_to_it(world: World, path: str, old: str, new: str) -> None:
    world.write(path, "first()\n")
    world.run(code(old, path))
    assert len(no_longer(world.run(code(new, path)))) == 1
    assert "".join(world.read(path).split()) == "".join(f"first(){old}{new}".split())


def test_a_use_stops_prune_but_not_a_replacement(world: World) -> None:
    use = "\n\n@limiter.limit\ndef mine(): ...\n"
    world.write("m.py", "app = 1\n")
    world.run(code("limiter = Limiter()"))
    world.write("m.py", world.read("m.py") + use)
    assert world.run(code("limiter = Limiter(100)")).warnings == ()
    assert world.read("m.py") == "app = 1\nlimiter = Limiter(100)\n" + use
    world.run()
    assert left(world.prune()) == [("m.py: limiter = Limiter(100)", "m.py uses limiter")]


@pytest.mark.parametrize(
    ("path", "text", "anchor", "old", "new", "expected"),
    [
        (
            "m.py",
            "class A:\n    def f(self):\n        g()\n",
            Function("f", within=Class("A")),
            "h(1)",
            'h(\n    1,\n    """\nx\n""",\n)',
            "class A:\n    def f(self):\n        g()\n        h(\n            1,\n"
            '            """\nx\n""",\n        )\n',
        ),
        (
            "m.ts",
            "function f() {\n  g();\n}\n",
            Function("f"),
            "h(1);",
            "h(1, {\n  a: 1,\n});",
            "function f() {\n  g();\n  h(1, {\n    a: 1,\n  });\n}\n",
        ),
    ],
)
def test_in_a_function(
    world: World, path: str, text: str, anchor: Function, old: str, new: str, expected: str
) -> None:
    world.write(path, text)
    world.run(code(old, path, anchor))
    assert world.run(code(new, path, anchor)).warnings == ()
    assert world.read(path) == expected


@pytest.mark.parametrize(("path", "sign"), [("m.py", "#"), ("m.ts", "//")])
def test_comments(world: World, path: str, sign: str) -> None:
    def version(number: int, above: str = "", beside: str = "") -> Operation:
        lines = [*([f"{sign} {above}"] if above else []), f"f(a, {number})", ""]
        return code("\n".join(lines)[:-1] + (f"  {sign} {beside}" if beside else ""), path)

    for text in ("", f"{sign} mine\n"):  # it's the first statement
        world.write(path, text)
        world.run(version(1, "one"))
        world.run(ops.InsertInto(path, Module(), f"{sign} two\nf(a, 1, 2)"))
        assert "one" not in world.read(path)
        assert world.read(path).replace("\n\n", "\n") == f"{text}{sign} two\nf(a, 1, 2)\n"
        (world.root / ".joinwright/manifest.toml").unlink()

    world.write(path, "g()\n")
    world.run(version(1, "one", "own"))
    world.run(version(1))  # other comments don't make it another statement
    changed = path == "m.py"  # in TypeScript, they aren't written yet (ADR-0037)
    assert world.read(path) == (
        "g()\nf(a, 1)\n" if changed else f"g()\n{sign} one\nf(a, 1)  {sign} own\n"
    )
    (world.root / ".joinwright/manifest.toml").unlink()

    world.write(path, "g()\n")
    world.run(version(1, "one", "own"))
    world.run(ops.InsertInto(path, Module(), f"{sign} two\nf(a, 1, 2)  {sign} new"))
    assert world.read(path).replace("  ", " ") == f"g()\n{sign} two\nf(a, 1, 2) {sign} new\n"
    # What someone wrote stays.
    world.write(path, f"g()\n{sign} my\nf(a, 1, 2)  {sign} note\n")
    world.run(ops.InsertInto(path, Module(), f"{sign} three\nf(a, 1)  {sign} newer"))
    assert world.read(path) == f"g()\n{sign} my\nf(a, 1)  {sign} note\n"


@pytest.mark.parametrize(
    ("path", "old", "changed", "new"),
    [
        ("m.py", "f(a)", "f(a, 9)", "f(a, 1)"),  # not the old one any more
        ("m.py", "f(a)", "f(\n    # mine\n    a\n)", "f(a, 1)"),
        ("m.ts", "f(a);", "f(\n  // mine\n  a\n);", "f(a, 1);"),
        ("m.py", "f(a)", "f(a); g()", "f(a, 1)"),
    ],
)
def test_what_was_changed_by_hand_stays(
    world: World, path: str, old: str, changed: str, new: str
) -> None:
    world.write(path, "")
    world.run(code(old, path))
    world.write(path, f"{changed}\n")
    world.run(code(new, path))
    assert world.read(path) == f"{changed}\n{new}\n"


def test_only_one_old_and_one_new(world: World) -> None:
    world.write("m.py", "")
    world.run(code("f()"))
    assert no_longer(world.run(code("f(1)"), code("f(2)"))) == ["m.py: f()"]
    assert world.read("m.py") == "f()\nf(1)\nf(2)\n"
    assert len(no_longer(world.run(code("f()")))) == 2
    # f() is still made, so f(1) and f(2) are the old ones, and each has one new version.
    assert world.run(code("f()"), code("f(1, 1)"), code("f(2, 2)")).warnings == ()
    assert world.read("m.py") == "f()\nf(1, 1)\nf(2, 2)\n"


def test_two_old_ones(world: World) -> None:
    world.write("m.py", "")
    world.run(code("f(1, 1)"), code("f(1, 2)"))
    assert len(no_longer(world.run(code("f(1)")))) == 2
    assert world.read("m.py") == "f(1, 1)\nf(1, 2)\nf(1)\n"


def test_a_project_that_has_both_isnt_repaired(world: World) -> None:
    world.write("m.py", "f(a, 1)\n")
    world.run(code("f(a)"))
    assert no_longer(world.run(code("f(a, 1)"))) == ["m.py: f(a)"]
    world.prune()
    assert world.read("m.py") == "f(a, 1)\n"


def test_another_place_isnt_the_same_thing(world: World) -> None:
    world.write("m.py", "def g():\n    pass\n")
    world.run(code("f(a)", anchor=Function("g")))
    assert no_longer(world.run(code("f(a, 1)"))) == ["m.py: f(a)"]


def test_off_and_on_again_with_a_new_version(world: World) -> None:
    world.write("m.py", "")
    world.run(code("f(a)"))
    assert no_longer(world.run()) == ["m.py: f(a)"]
    assert world.run(code("f(a, 1)")).warnings == ()
    assert world.read("m.py") == "f(a, 1)\n"
    assert world.recorded == ["f(a, 1)"]


def test_what_was_there_before_is_replaced_and_keeps_its_mark(world: World) -> None:
    world.write("m.py", "x = 1\n")
    world.run(code("x = 1"))
    assert world.run(code("x = 2")).warnings == ()
    assert world.read("m.py") == "x = 2\n"
    assert world.marks == {"x = 2": (True, True)}


@pytest.mark.parametrize("path", ["m.py", "m.ts"])
def test_recorded_code_that_isnt_valid(world: World, path: str) -> None:
    world.write(path, "")
    world.run(code("f(a)", path))
    manifest = world.read(".joinwright/manifest.toml")
    world.write(".joinwright/manifest.toml", manifest.replace("f(a)", "f(a"))
    assert no_longer(world.run(code("f(a, 1)", path))) == [f"{path}: f(a"]


def test_a_part_of_something_else_stays(world: World) -> None:
    world.write("m.py", "")
    world.run(code("f(a)\ng()"), gen="two")
    world.run(code("f(a)"))
    world.run(code("f(a, 1)"))
    assert world.read("m.py") == "f(a)\ng()\nf(a, 1)\n"


KEY = "def key(r): return r"
ORDER = [
    (["limiter = f()"], [KEY, "limiter = f(key)"]),
    (["app.use('c')"], ["O = ['*']", "app.use('c', o=O)"]),
    (["a = 1", "b = 2"], ["b = 3", "a = f(b)"]),
    (["app.use(1)"], ["if f(): O = 1\nelse: O = 2", "app.use(1, lambda: O)"]),
    # The old b is still above, but the new one is below.
    (["b = 1", "a = f()"], ["c = 2", "b = f(c)", "a = f(b, c)"]),
]


@pytest.mark.parametrize("anchor", [None, Function("go")])
@pytest.mark.parametrize(("old", "new"), ORDER)
def test_no_name_is_used_above_its_definition(
    world: World, anchor: Function | None, old: list[str], new: list[str]
) -> None:
    world.write("m.py", "def go():\n    pass\n" if anchor else "")
    world.run(*(code(text, anchor=anchor) for text in old))
    plan = [code(text, anchor=anchor) for text in new]
    assert no_longer(world.run(*plan))
    for _ in range(2):
        execute(world.read("m.py"))
        assert not world.run(*plan).has_changes
        assert left(world.prune()) == []
    assert not any(line.strip() in old for line in world.read("m.py").splitlines())


def execute(text: str) -> dict[str, object]:
    """Run the file, with anything it needs from elsewhere made up."""
    text = "\n".join(line for line in text.splitlines() if not line.startswith("from "))
    names: dict[str, object] = {"app": Mock(), "f": lambda *args: args, "g": lambda *args: args}
    exec(text + "\nif 'go' in globals(): go()", names)
    return names


def test_a_name_thats_defined_above_is_no_obstacle(world: World) -> None:
    world.write("m.py", "app = f()\n")
    world.run(code("app.use(1)"), code("x = 1"))
    world.write("m.py", world.read("m.py") + "app = f(app)\n")
    assert world.run(code("app.use(1, app)"), code("x = 1")).warnings == ()
    assert world.read("m.py") == "app = f()\napp.use(1, app)\nx = 1\napp = f(app)\n"


def test_code_that_this_python_cant_read(world: World) -> None:
    world.write("m.py", "")
    world.run(code("x = 1"))
    world.write("m.py", 'x = 1\nprint(t"{x}")\n')  # new in Python 3.14
    world.run(code("x = 2"))
    replaced = world.read("m.py").startswith("x = 2")
    assert replaced == (sys.version_info >= (3, 14))


@pytest.mark.parametrize(
    ("definition", "stays"),
    [
        ("const O = 1;", True),
        ("export class O {}", True),
        ("O = make();", True),
        ("O = wrap(O);", False),
        ("a.O = 1;", False),
        ("function O() {}", False),  # these are there from the start
        ("type O = 1;", False),
    ],
)
def test_the_order_in_typescript(world: World, definition: str, stays: bool) -> None:
    world.write("m.ts", "")
    world.run(code("app.use(1);", "m.ts"))
    plan = [code(definition, "m.ts"), code("app.use(1, { O });", "m.ts")]
    result = world.run(*plan)
    text = world.read("m.ts")
    assert no_longer(result) == (["m.ts: app.use(1);"] if stays else [])
    assert (text.index("{ O }") > text.index(definition)) == stays
    assert left(world.prune()) == []
    assert "app.use(1);" not in world.read("m.ts")


def test_an_old_version_that_something_above_the_new_one_uses_stays(world: World) -> None:
    world.write("m.py", "")
    world.run(code("x = 1"))
    world.write("m.py", "x = 1\nprint(x)\n")
    world.run(code("k = 2"), code("x = f(k)"))
    assert world.read("m.py") == "x = 1\nprint(x)\nk = 2\nx = f(k)\n"
    assert left(world.prune()) == [("m.py: x = 1", "m.py uses x")]
    world.write("m.py", "x = 1\nk = 2\nx = f(k)\nprint(x)\n")
    assert left(world.prune()) == []
    assert world.read("m.py") == "k = 2\nx = f(k)\nprint(x)\n"


# --- shared with other runs ---------------------------------------------------------------


def test_shared_with_another_setup(world: World) -> None:
    users, billing = ({"options": {"name": name}} for name in ("users", "billing"))
    world.write("m.py", "")
    for setup in (users, billing):
        world.run(code("setup(app)"), names("a", "x"), **setup)  # type: ignore[arg-type]
    result = world.run(code("setup(app, 2)"), names("b", "x"), **users)  # type: ignore[arg-type]
    assert result.warnings == (
        "updated setup(app) in m.py, also set by gen --name billing.",
        "updated from a import x in m.py, also set by gen --name billing.",
    )
    assert world.read("m.py") == "from b import x\n\nsetup(app, 2)\n"
    result = world.run(code("setup(app, 2)"), names("b", "x"), **billing)  # type: ignore[arg-type]
    assert result.warnings == ()
    assert set(world.marks.values()) == {(False, False)}


def test_a_statement_that_another_generator_has(world: World) -> None:
    world.write("m.py", "")
    world.run(code("setup(app)"), gen="other")
    world.run(code("setup(app)"))
    assert world.run(code("setup(app, 2)")).warnings == ()
    assert world.read("m.py") == "setup(app)\nsetup(app, 2)\n"


def test_an_import_that_another_generator_has(world: World) -> None:
    world.write("m.py", "")
    world.run(names("a", "x"), gen="other")
    world.run(names("a", "x"))
    for settings_ in ({}, {"on_hand_edit": "overwrite"}):
        with pytest.raises(ConflictError) as info:
            world.run(names("b", "x"), **settings_)
        assert str(info.value) == (
            "AddImport 'm.py': 'x' is already the name of another import, from a, made by a"
            " different generator (other), so the code that uses it would change its meaning"
        )
        assert info.value.hint == (
            "If both generators have a new version, 'joinwright regenerate' repeats them together."
            " Otherwise, rename one of the two in the generators and run again. --overwrite can't"
            " replace it."
        )
    assert world.read("m.py") == "from a import x\n"


def test_an_import_that_another_setup_made(world: World) -> None:
    world.write("m.py", "")
    world.run(names("a", "z", "x"), options={"n": 1})
    with pytest.raises(ConflictError, match=r"made by another run \(gen --n 1\), so") as info:
        world.run(names("b", "y", "x"), options={"n": 2})
    assert str(info.value.hint).startswith("Rename one of the two in the generator and")


@pytest.mark.parametrize("same", [True, False])
def test_regenerate_with_a_new_version(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    same: bool,
) -> None:
    """Two setups and another generator, all with the same lines; ``same``: all change them."""
    monkeypatch.chdir(tmp_path)
    project = Project(tmp_path, {"m.py": "import os\n"})
    version = {"one": 1, "two": 1}

    def build(name: str) -> None:
        (tmp_path / ".joinwright/generators").mkdir(parents=True, exist_ok=True)
        number = version[name]
        (tmp_path / f".joinwright/generators/{name}.py").write_text(
            "from dataclasses import dataclass\n"
            "from joinwright import Plan, generator, ops\n"
            "from joinwright.anchors import Module\n\n"
            "@dataclass\nclass O:\n    n: int = 0\n\n"
            f"@generator({name!r}, options=O, identity=('n',))\n"
            "def make(opts, ctx):\n"
            f"    v = {number} if opts.n < 2 or {same} else 1\n"
            "    call = 'setup(app)' if v == 1 else 'setup(app, 2)'\n"
            f"    imports = [ops.AddImport('m.py', f'a{number}', ['x'])]\n"
            "    return Plan([*imports, ops.InsertInto('m.py', Module(), call)])\n"
        )

    def cli(*words: str) -> str:
        code = main(list(words))
        output = "".join(capsys.readouterr())
        assert code == 0, output
        return output

    for name in version:
        build(name)
    for words in (("one", "--n", "1"), ("one", "--n", "2"), ("two",)):
        cli("run", *words)
    assert project.read("m.py") == "import os\nfrom a1 import x\nsetup(app)\n"
    for name in version:
        version[name] = 2
        build(name)
    cli("regenerate")
    text = project.read("m.py")
    assert text.startswith("import os\nfrom a2 import x\n")
    assert "setup(app, 2)" in text
    assert "Nothing to change" in cli("regenerate")
    assert project.read("m.py") == text
    cli("prune")
    calls = ["setup(app, 2)"] if same else ["setup(app)", "setup(app, 2)"]
    assert sorted(project.read("m.py").splitlines()[2:]) == calls


# --- requirements -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key",
    [DEPS, "project.optional-dependencies.web", "dependency-groups.dev", "build-system.requires"],
)
def test_a_requirement(world: World, key: str) -> None:
    table, _, name = key.rpartition(".")
    text = f"[{table}]\n{name} = [\n  'a',\n  'Httpx>=1',  # note\n  'b',\n]\n"
    world.write("pyproject.toml", text)
    world.run(dep("Httpx>=1", key))
    assert world.run(dep("httpx[http2]>=2", key)).warnings == ()
    assert world.read("pyproject.toml") == text.replace("Httpx>=1", "httpx[http2]>=2")
    assert world.marks == {'"httpx[http2]>=2"': (False, False)}


@pytest.mark.parametrize(
    ("key", "old", "new"),
    [
        (DEPS, "httpx", "httpx2"),
        ("tool.ruff.lint.select", "E", "B"),
        ("tool.x.deps", "httpx>=1", "httpx>=2"),
    ],
)
def test_other_elements_are_added(world: World, key: str, old: str, new: str) -> None:
    world.write("pyproject.toml", "")
    world.run(dep(old, key))
    assert len(no_longer(world.run(dep(new, key)))) == 1
    assert f'["{old}", "{new}"]' in world.read("pyproject.toml")


def test_two_requirements_for_a_package(world: World) -> None:
    old, new = "x<2; python_version<'3.13'", "x>=2; python_version>='3.13'"
    world.write("pyproject.toml", "")
    world.run(dep(old), dep(new))
    assert world.run(dep(old), dep(new.replace("=2", "=3"))).warnings == ()
    assert world.recorded == [f'"{old}"', f'"{new.replace("=2", "=3")}"']


def test_an_element_of_a_python_list_is_added(world: World) -> None:
    world.write("m.py", "L = []\n")
    world.run(ops.AppendToList("m.py", Variable("L"), "f(1)"))
    assert len(no_longer(world.run(ops.AppendToList("m.py", Variable("L"), "f(1, 2)")))) == 1


# --- imports ------------------------------------------------------------------------------

IMPORTS = [
    ("import z\n", names("a", "x"), names("b", "x"), "import z\nfrom b import x\n"),
    # Where it was, with its comment.
    ("", names("a", "x"), ops.AddImport("m.py", "c.x as x"), "import c.x as x\n"),
    ("", names("a", "x", "y"), names("b", "x", "y"), "from b import x, y\n"),
    ("from b import q\n", names("a", "x"), names("b", "x"), "from b import q, x\n"),
    ("from a import q\n", names("a", "x"), names("b", "x"), "from a import q\nfrom b import x\n"),
    ("", names("a", "x as y"), names("a", "z as y"), "from a import z as y\n"),
]


@pytest.mark.parametrize(("text", "old", "new", "expected"), IMPORTS)
def test_an_import(world: World, text: str, old: Operation, new: Operation, expected: str) -> None:
    world.write("m.py", text)
    world.run(old)
    assert world.run(new).warnings == ()
    assert world.read("m.py") == expected
    assert len(world.recorded) == 1
    assert not world.run(new).manifest_updated
    world.run()
    world.prune()
    assert world.read("m.py") == text


@pytest.mark.parametrize("path", ["m.py", "m.ts"])
def test_an_import_stays_in_its_place(world: World, path: str) -> None:
    remark, folder = ("#", ".") if path == "m.py" else ("//", "./")
    world.write(path, "")
    world.run(names(f"{folder}a", "x", path=path), names(f"{folder}c", "z", path=path))
    first, second = world.read(path).splitlines()
    world.write(path, f"{first}  {remark} note\n{second}\n")
    new = (names(f"{folder}b", "x", path=path), names(f"{folder}c", "z", path=path))
    assert world.run(*new).warnings == ()
    changed = first.replace(f"{folder}a", f"{folder}b")
    assert world.read(path) == f"{changed}  {remark} note\n{second}\n"
    # Name by name, so "a" keeps its other ones.
    world.run(names(f"{folder}b", "x", "y", path=path), names(f"{folder}c", "z", path=path))
    world.run(names(f"{folder}b", "x", path=path), names(f"{folder}c", "z", "y", path=path))
    assert world.read(path) == f"{changed}  {remark} note\n{second.replace('z', 'z, y')}\n"
    world.run(names(f"{folder}d", "x", path=path), names(f"{folder}b", "y", path=path))
    assert world.read(path).count("\n") == 3


def test_imports_go_name_by_name(world: World) -> None:
    world.write("m.py", "from a import u\n")
    world.run(names("a", "u", "x", "y"), options={"n": 1})
    world.run(names("a", "y"), options={"n": 2})
    assert world.run(names("a", "u", "x"), names("b", "y"), options={"n": 1}).warnings == (
        "updated from a import y in m.py, also set by gen --n 2.",
    )
    assert world.read("m.py") == "from a import u, x\nfrom b import y\n"
    assert world.marks == {"from a import u, x": (("u",), False), "from b import y": (False, False)}
    # Only what's left of an old import is in the warning.
    world.run(names("a", "u", "x", "z"), options={"n": 1})
    assert no_longer(world.run(names("b", "x"), options={"n": 1})) == ["m.py: from a import z"]
    assert world.read("m.py") == "from a import u, z\nfrom b import y, x\n"


@pytest.mark.parametrize("by_hand", [True, False])
def test_whats_left_of_an_import_is_still_pruned(world: World, by_hand: bool) -> None:
    one, two = names("m", "p", "q"), names("m", "p")
    world.write("m.py", "")
    world.run(one, options={"n": 1})
    world.run(two, options={"n": 1})  # q is no longer generated
    if by_hand:
        world.write("m.py", "from m import q\nfrom mine import p\n")
        world.run(options={"n": 1})
    else:
        world.run(two, options={"n": 2})
        world.run(names("n", "p"), options={"n": 2})
        world.run(options={"n": 1})
        world.run(options={"n": 2})
    assert left(world.prune()) == []
    assert world.read("m.py") == ("from mine import p\n" if by_hand else "")


def test_a_type_becomes_a_value(world: World) -> None:
    world.write("m.ts", "")
    world.run(names("./a", "type T", "x", path="m.ts"))
    assert world.run(names("./a", "T", "x", path="m.ts")).warnings == ()
    assert world.read("m.ts") == 'import { T, x } from "./a";\n'


CONFLICTS = [
    ("from a import x\n", names("b", "x"), "'x' is already the name of another import, from a, so"),
    ("from .a import x\n", names("a", "x"), "another import, from .a, so"),
    ("import a.x as x\n", names("b", "x"), "another import, of a.x, so"),
    ("from a import xml\n", ops.AddImport("m.py", "xml.dom"), "another import, from a, so"),
    ("def x(): ...\n", names("b", "x"), "already has a function named 'x', on line 1, so"),
    ("\nclass x: ...\n", names("b", "x"), "already has a class named 'x', on line 2, so"),
    ("x = 1\n", names("b", "x"), "already has a variable named 'x', on line 1, so"),
    ("for x in y: ...\n", names("b", "x"), "a variable named 'x', on line 1, so"),
    ("with f() as (x, y): ...\n", names("b", "y"), "a variable named 'y', on line 1, so"),
    ("if TYPE_CHECKING:\n    from a import x\n", names("b", "x"), "another import, from a, so"),
    (
        "if t.TYPE_CHECKING:\n    from b import x\nelse:\n    x = 1\n",
        names("b", "x"),
        "a variable named 'x', on line 4, so",
    ),
    (
        "try:\n    import x\nexcept ImportError:\n    import y as x\n",
        ops.AddImport("m.py", "z as x"),
        "another import, of x, so",
    ),
    ("import y as x\ntry:\n    import x\nfinally: ...\n", ops.AddImport("m.py", "x"), "of y, so"),
]


@pytest.mark.parametrize(("text", "op", "message"), CONFLICTS)
def test_an_import_that_changes_a_name_is_a_conflict(
    world: World, text: str, op: Operation, message: str
) -> None:
    world.write("m.py", text)
    for on_hand_edit in ("stop", "keep", "overwrite"):
        with pytest.raises(ConflictError) as info:
            world.run(op, on_hand_edit=on_hand_edit)
        assert message in str(info.value)
        assert str(info.value).endswith("so the code that uses it would change its meaning")
        assert str(info.value.hint).endswith("--overwrite can't replace it.")
    assert world.read("m.py") == text


ALTERNATIVE = "try:\n    import tomllib\nexcept ImportError:\n    import tomli as tomllib\n"
NO_CONFLICTS = [
    ("import xml.dom\n", ops.AddImport("m.py", "xml.sax"), "import xml.dom\nimport xml.sax\n"),
    ("import os.path as p\n", names("os", "path as p"), None),
    ("def f():\n    x = 1\n", names("b", "x"), "from b import x\n\ndef f():\n    x = 1\n"),
    ("from b import x\nx = wrap(x)\n", names("b", "x"), "from b import x\nx = wrap(x)\n"),
    # The file already does what the generator wants, or something else where it can't.
    (ALTERNATIVE, ops.AddImport("m.py", "tomllib"), ALTERNATIVE),
    (ALTERNATIVE, ops.AddImport("m.py", "tomli as tomllib"), ALTERNATIVE),
    (
        "if new:\n    from b import x\nelse:\n    x = None\n",
        names("b", "x"),
        "if new:\n    from b import x\nelse:\n    x = None\n",
    ),
    (
        "if TYPE_CHECKING:\n    from b import x\n",
        names("b", "x"),
        "from b import x\n\nif TYPE_CHECKING:\n    from b import x\n",
    ),
]


@pytest.mark.parametrize(("text", "op", "expected"), NO_CONFLICTS)
def test_an_import_that_changes_nothing(
    world: World, text: str, op: Operation, expected: str | None
) -> None:
    world.write("m.py", text)
    assert world.run(op).warnings == ()
    if expected is not None:
        assert world.read("m.py") == expected


def test_an_import_that_was_there_before_isnt_replaced(world: World) -> None:
    world.write("m.py", "from a import x\n")
    world.run(names("a", "x"))
    with pytest.raises(ConflictError, match="another import, from a, so"):
        world.run(names("b", "x"))


def test_the_message_is_about_what_cant_be_replaced(world: World) -> None:
    world.write("m.py", "y = 1\n")
    world.run(names("a", "x"))
    with pytest.raises(ConflictError, match="a variable named 'y'"):
        world.run(names("b", "x", "y"))
    assert world.read("m.py") == "from a import x\n\ny = 1\n"


def test_an_import_that_cant_be_taken_out(world: World) -> None:
    world.write("m.py", "")
    world.run(names("a", "x"))
    world.write("m.py", "from a import x; f()\n")
    with pytest.raises(ConflictError, match="another import, from a, so"):
        world.run(names("b", "x"))


def test_an_import_changed_by_hand(world: World) -> None:
    world.write("m.py", "")
    world.run(names("a", "x"))
    world.write("m.py", "from mine import x\n")
    with pytest.raises(HandEditError, match="another import, from mine, so"):
        world.run(names("a", "x"))
    with pytest.raises(ConflictError, match="another import, from mine, so"):
        world.run(names("a", "x"), on_hand_edit="overwrite")
    world.run(names("a", "x"), on_hand_edit="keep")
    assert world.read("m.py") == "from mine import x\n"
    assert world.run().warnings == ()  # it's gone, so there's nothing to remove
    assert world.recorded == []


def test_an_import_removed_by_hand_isnt_restored_over_another(world: World) -> None:
    world.write("m.py", "")
    world.run(names("a", "x"))
    world.write("m.py", "")
    assert len(world.run(names("a", "x")).skipped) == 1
    world.write("m.py", "from mine import x\n")
    assert len(world.run(names("a", "x")).skipped) == 1
    with pytest.raises(ConflictError, match="another import, from mine, so"):
        world.run(names("a", "x"), restore=True)


# --- everything together ------------------------------------------------------------------

VERSIONS: list[list[list[Operation]]] = [
    [
        [code("f(0)")],
        [code("f(0, 1)")],
        [code("k = 1"), code("f(0, k)")],
        [code("def h(): return 1"), code("k = h()"), code("f(0, k, h)")],
        [code("g(0)")],
    ],
    [[code("x = 1")], [code("x = 2")], [code("y = 1"), code("x = y")], [code("y = 2")]],
    [[names("m", "p", "q")], [names("m", "p")], [names("n", "q")]],
    [[names("n", "p")], [names("o", "p", "r")]],
]
RUNS = st.lists(
    st.tuples(st.sampled_from(["1", "2"]), st.tuples(*(st.integers(0, len(v)) for v in VERSIONS))),
    min_size=1,
    max_size=5,
)


@settings(max_examples=60, deadline=None)
@given(runs=RUNS)
def test_random_versions(runs: list[tuple[str, tuple[int, ...]]]) -> None:
    """Each line is there once, a second run changes nothing, and what's the user's stays."""
    with tempfile.TemporaryDirectory() as folder:
        world = World(Path(folder))
        mine = "from json import loads\n\nmine = 1\n"
        world.write("m.py", mine)
        for setup, choices in runs:
            plan = [
                op
                for version, number in zip(VERSIONS, choices, strict=True)
                if number < len(version)
                for op in version[number]
            ]
            before = world.read("m.py")
            try:
                world.run(*plan, options={"n": setup})
            except ConflictError:
                assert world.read("m.py") == before
                continue
            text = world.read("m.py")
            lines = text.splitlines()
            assert len(set(filter(None, lines))) == len([*filter(None, lines)])
            again = world.run(*plan, options={"n": setup})
            assert (again.has_changes, again.warnings) == (False, ())
            execute(text)
        for setup in ("1", "2"):
            world.run(options={"n": setup})
        assert left(world.prune()) == []
        assert world.read("m.py") == mine
