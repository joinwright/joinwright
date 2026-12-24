"""``joinwright prune`` and what a run records for it (ADR-0032, ADR-0033)."""

import tempfile
import textwrap
from collections.abc import Callable
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from joinwright import Operation, Plan, execute, ops
from joinwright._cli import main
from joinwright._engine import Result
from joinwright._manifest import MANIFEST_PATH, Manifest, dumps, loads
from joinwright._prune import CHANGED, Left, Pruned, prune, prune_runs
from joinwright._repeat import find_runs
from joinwright._workspace import Workspace
from joinwright.anchors import Class, Function, Module, Variable
from joinwright.errors import HandEditError, JoinwrightError, OptionsError, WriteError

from .test_remove import ROUND_TRIPS

FROM_A = "m.py: from a import "


class World:
    """A project, and runs of plans in it."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def write(self, path: str, text: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def read(self, path: str) -> str:
        return (self.root / path).read_text()

    def run(self, *plan: Operation, gen: str = "gen", **settings: object) -> Result:
        return execute(Plan(plan), self.root, dry_run=False, generator=gen, **settings)  # type: ignore[arg-type]

    def prune(self, *paths: str, keep: tuple[str, ...] = (), dry_run: bool = False) -> Pruned:
        return prune(Workspace(self.root), paths, keep=keep, dry_run=dry_run)

    def forget(self, gen: str = "gen", *, dry_run: bool = False) -> Pruned:
        workspace = Workspace(self.root)
        return prune_runs(workspace, find_runs(workspace, gen, None), dry_run=dry_run)

    @property
    def manifest(self) -> Manifest:
        if not (self.root / MANIFEST_PATH).exists():
            return Manifest()
        return loads(self.read(MANIFEST_PATH))

    @property
    def recorded(self) -> list[str]:
        """The entries, files first."""
        edits = sorted(str(edit.code) for edit in self.manifest.edits)
        return [*sorted(self.manifest.files), *edits]

    @property
    def marks(self) -> dict[str, tuple[object, bool]]:
        """What was there before, and whether it was replaced."""
        entries = {path: (f.adopted, f.replaced) for path, f in self.manifest.files.items()}
        return entries | {str(e.code): (e.adopted, e.replaced) for e in self.manifest.edits}


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def no_longer(result: Result) -> list[str]:
    """What the run's warning says it no longer generates."""
    if not result.warnings:
        return []
    (warning,) = result.warnings
    first, *lines, last = warning.split("\n")
    assert "no longer generate" in first
    assert "joinwright prune" in last
    return [line.removeprefix("  ") for line in lines]


def left(pruned: Pruned) -> list[tuple[str, str]]:
    return [(item.what, item.reason) for item in pruned.left]


# --- each op in each language ------------------------------------------------------------


@pytest.mark.parametrize(("source", "op"), ROUND_TRIPS, ids=lambda x: str(x)[:120])
def test_made_no_longer_generated_and_pruned(world: World, source: str, op: Operation) -> None:
    region = "# BEGIN joinwright:mine\n# END joinwright:mine\n"
    if op.path.endswith(".ts"):
        region = region.replace("#", "//")
    for text in (source, source if op.path.endswith(".json") else source + region):
        world.write(op.path, text)
        world.run(op)
        made = world.read(op.path)
        assert len(no_longer(world.run())) == 1
        pruned = world.prune()
        assert pruned.left == ()
        assert world.read(op.path) == text
        assert world.recorded == []
        assert world.run(op).warnings == ()
        assert world.read(op.path) == made
        assert "version = 1\n" in world.read(MANIFEST_PATH)
        (world.root / MANIFEST_PATH).unlink()


def test_a_file_and_its_folders(world: World) -> None:
    world.write("keep.txt", "")
    world.run(ops.CreateFile("a/b/c.py", "x = 1\n"), ops.CreateFile("a/d.txt", "d\n"))
    world.write("a/b/__pycache__/c.pyc", "")
    assert no_longer(world.run()) == ["a/b/c.py", "a/d.txt"]
    assert world.prune("a/b/c.py").changes[0].kind == "delete"
    assert not (world.root / "a/b").exists()
    assert (world.root / "a/d.txt").exists()
    world.prune()
    assert sorted(p.name for p in world.root.iterdir()) == [".joinwright", "keep.txt"]


def test_a_folder_with_anything_else_stays(world: World) -> None:
    world.run(ops.CreateFile("a/c.py", "x = 1\n"))
    world.write("a/__pycache__/c.pyc", "")
    world.write("a/mine.txt", "")
    world.run()
    world.prune()
    assert sorted(p.name for p in (world.root / "a").iterdir()) == ["__pycache__", "mine.txt"]


def test_a_dry_run_writes_nothing(world: World) -> None:
    world.run(ops.CreateFile("a.txt", "x\n"))
    world.run()
    before = world.read(MANIFEST_PATH)
    pruned = world.prune(dry_run=True)
    assert pruned.diff == "--- a/a.txt\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n"
    assert world.read("a.txt") == "x\n"
    assert world.read(MANIFEST_PATH) == before


def test_a_statement_goes_before_the_import_it_uses(world: World) -> None:
    world.write("m.py", "x = 1\n")
    plan = [
        ops.AddImport("m.py", "json"),
        ops.InsertInto("m.py", Module(), "print(json.dumps(x))"),
        ops.CreateFile("n.py", "import json\n"),
    ]
    world.run(*plan)
    world.run(ops.AddImport("n.py", "os"), gen="other")
    world.run(gen="other")
    world.run()
    pruned = world.prune()
    assert pruned.left == ()
    assert world.read("m.py") == "x = 1\n"
    assert not (world.root / "n.py").exists()  # once the other run's import is gone
    assert world.recorded == []


def test_an_edit_in_a_function_that_goes_too(world: World) -> None:
    world.write("m.py", "x = 1\n")
    world.run(
        ops.InsertInto("m.py", Module(), "def f():\n    return 1"),
    )
    world.run(ops.InsertInto("m.py", Function("f"), "a()", position="start"), gen="other")
    world.run()
    world.run(gen="other")
    assert world.prune().left == ()
    assert world.read("m.py") == "x = 1\n"


# --- what another record needs -----------------------------------------------------------


def test_only_some_names_of_an_import(world: World) -> None:
    world.write("m.py", "")
    world.run(ops.AddImport("m.py", "a", names=["x", "y"]))
    assert no_longer(world.run(ops.AddImport("m.py", "a", names=["x"]))) == [FROM_A + "y"]
    assert world.prune().left == ()
    assert world.read("m.py") == "from a import x\n"
    assert world.recorded == ["from a import x"]


def test_widening_an_import_gives_no_warning(world: World) -> None:
    world.write("m.py", "")
    world.run(ops.AddImport("m.py", "a", names=["x"]))
    assert world.run(ops.AddImport("m.py", "a", names=["x", "y"])).warnings == ()
    assert world.recorded == ["from a import x, y"]
    assert not world.prune().found


def test_only_some_keys_of_a_table(world: World) -> None:
    world.write("a.toml", "")
    world.run(ops.SetKey("a.toml", "tool.x", {"a": 1, "b": 2}))
    result = world.run(ops.SetKey("a.toml", "tool.x.a", 1))
    assert no_longer(result) == ["a.toml: tool.x.b = 2"]
    world.run(ops.SetKey("a.toml", "tool.x.a", 2))  # b is still as it was made
    assert world.prune().left == ()
    assert world.read("a.toml") == "[tool]\nx = {a = 2}\n"
    assert world.recorded == ["2"]


def test_two_setups_that_overlap(world: World) -> None:
    world.write("m.py", "")
    world.write("a.toml", "")
    first = [
        ops.AddImport("m.py", "a", names=["x", "y"]),
        ops.SetKey("a.toml", "t", {"a": 1, "b": 2}),
        ops.SetKey("a.toml", "same", 1),
    ]
    world.run(*first, options={"n": 1})
    second = [
        ops.AddImport("m.py", "a", names=["y", "z"]),
        ops.SetKey("a.toml", "t.b", 2),
        ops.SetKey("a.toml", "same", 1),
    ]
    world.run(*second, options={"n": 2})
    assert no_longer(world.run(options={"n": 1})) == ["a.toml: t.a = 1", FROM_A + "x"]
    assert world.prune().left == ()
    assert world.read("m.py") == "from a import y, z\n"
    assert world.read("a.toml") == "t = {b = 2}\nsame = 1\n"
    assert world.run(*second, options={"n": 2}).changes == ()


@pytest.mark.parametrize(
    ("stale", "live"),
    [
        (ops.SetKey("a.toml", "x", {"a": 1}), ops.SetKey("a.toml", "x.a", 1)),
        (ops.SetKey("a.toml", "x.a", 1), ops.SetKey("a.toml", "x", {"a": 1})),
        (ops.AppendToArray("a.toml", "x", "a"), ops.SetKey("a.toml", "x", ["a"])),
        (ops.AppendToArray("a.toml", "x", "a"), ops.AppendToArray("a.toml", "x", "a")),
        (ops.InsertInto("m.py", Module(), "f( 1 )"), ops.InsertInto("m.py", Module(), "f(1)")),
        (
            ops.InsertInto("m.py", Module(), "def f(): ...", position="start"),
            ops.InsertInto("m.py", Variable("X"), "def f(): ...", position="after"),
        ),
        (
            ops.AppendToList("m.py", Variable("X"), "1"),
            ops.AppendToList("m.py", Variable("X"), "1"),
        ),
        (ops.ReplaceRegion("m.py", "r", "y\n"), ops.ReplaceRegion("m.py", "r", "y\n")),
        (ops.AddImport("m.ts", "a", names=["type T"]), ops.AddImport("m.ts", "a", names=["T"])),
        (ops.AddDependency("pyproject.toml", "a>=1"), ops.AddDependency("pyproject.toml", "a>=2")),
    ],
)
def test_what_a_live_record_covers_gives_no_warning(
    world: World, stale: Operation, live: Operation
) -> None:
    world.write("m.py", "X = []\n")
    world.write("m.ts", "")
    world.write("a.toml", "")
    world.write("pyproject.toml", '[project]\nname = "x"\ndependencies = []\n')
    world.run(live, options={"n": 1})
    world.run(stale, options={"n": 2})
    text = world.read(live.path)
    assert world.run(options={"n": 2}).warnings == ()
    assert len(world.recorded) == 1
    assert world.read(live.path) == text


@pytest.mark.parametrize(
    ("made", "inside", "path", "what"),
    [
        (
            ops.SetKey("a.toml", "x", ["a"]),
            ops.AppendToArray("a.toml", "x", "b"),
            "a.toml",
            'x = ["a"]',
        ),
        (
            ops.InsertInto("m.py", Module(), "class A:\n    x = 1"),
            ops.InsertInto("m.py", Class("A"), "y = 1"),
            "m.py",
            "class 'A'",
        ),
    ],
)
def test_what_a_live_edit_is_in_stays_until_that_is_gone(
    world: World, made: Operation, inside: Operation, path: str, what: str
) -> None:
    world.write(path, "")
    world.run(made)
    world.run(inside, gen="other")
    world.run()
    for _ in range(2):
        pruned = world.prune()
        assert left(pruned) == [(f"{path}: {what}", "other has edits in it")]
        assert pruned.changes == ()
    world.run(gen="other")
    assert world.prune().left == ()
    assert world.read(path).strip() == ""


@pytest.mark.parametrize("there", [True, False])
def test_a_file_with_a_live_edit_in_it_stays(world: World, there: bool) -> None:
    world.run(ops.CreateFile("a.py", "import os\n" if there else "x = 1\n"))
    world.run(ops.AddImport("a.py", "os"), gen="other")
    assert world.marks["import os"] == (there, False)
    world.run()
    assert left(world.prune()) == [("a.py", "other has edits in it")]
    assert no_longer(world.run(gen="other")) == ([] if there else ["a.py: import os"])
    assert world.prune().left == ()
    assert not (world.root / "a.py").exists()


def test_an_edit_that_a_generated_file_has_itself_stays(world: World) -> None:
    world.write("a.py", "")
    world.run(ops.AddImport("a.py", "os"), gen="other")
    result = world.run(ops.CreateFile("a.py", "import os\n"))  # it finds the same text
    assert result.changes == ()
    world.run(gen="other")
    world.prune()
    assert world.read("a.py") == "import os\n"
    assert world.recorded == ["a.py"]


def test_a_rewritten_file_that_has_another_runs_edit_in_it(world: World) -> None:
    world.run(ops.CreateFile("a.py", "x = 1\n"))
    world.run(ops.AddImport("a.py", "os"), gen="other")
    world.run(ops.CreateFile("a.py", "import os\n\nx = 2\n"), on_hand_edit="overwrite")
    assert world.marks["import os"] == (True, False)
    assert world.run(gen="other").warnings == ()


def test_removing_never_takes_a_live_edit_along(world: World) -> None:
    world.write("m.py", "")
    world.run(ops.InsertInto("m.py", Module(), "a()\nb()"))
    world.run(ops.InsertInto("m.py", Module(), "b()"), gen="other")
    world.run()
    assert left(world.prune()) == [("m.py: a()", "other needs it")]
    assert world.read("m.py") == "a()\nb()\n"


# --- what was there before ----------------------------------------------------------------


def test_what_was_there_before_is_marked_and_never_removed(world: World) -> None:
    world.write("m.py", "import os\nfrom a import x\n\nL = [1]\nf()\n")
    world.write("a.toml", 'n = 1\nl = ["a"]\nt = {a = 1, b = 2}\n')
    world.write("f.txt", "f\n")
    files = [world.read(path) for path in ("m.py", "a.toml", "f.txt")]
    world.run(
        ops.AddImport("m.py", "os"),
        ops.AddImport("m.py", "a", names=["x", "y"]),
        ops.AppendToList("m.py", Variable("L"), "1"),
        ops.InsertInto("m.py", Module(), "f()"),
        ops.SetKey("a.toml", "n", 1),
        ops.SetKey("a.toml", "t", {"a": 1, "b": 2}),
        ops.AppendToArray("a.toml", "l", "a"),
        ops.CreateFile("f.txt", "f\n"),
    )
    assert world.marks == {
        "import os": (True, False),
        "from a import x, y": (("x",), False),
        "1": (True, False),
        "f()": (True, False),
        '{"a": 1, "b": 2}': (True, False),
        '"a"': (True, False),
        "f.txt": (True, False),
    }
    assert "version = 2\n" in world.read(MANIFEST_PATH)
    assert no_longer(world.run()) == [FROM_A + "y"]
    assert world.prune().left == ()
    assert [world.read(path) for path in ("m.py", "a.toml", "f.txt")] == files
    assert world.recorded == []
    assert "version = 1\n" in world.read(MANIFEST_PATH)


def test_what_another_entry_covers_was_not_there_before(world: World) -> None:
    world.write("m.py", "from a import x\n")
    world.run(ops.AddImport("m.py", "a", names=["x", "y"]), options={"n": 1})
    world.run(ops.AddImport("m.py", "a", names=["y"]), options={"n": 2})
    assert world.marks["from a import y"] == (False, False)
    world.run(ops.AddImport("m.py", "a", names=["x"]), options={"n": 3})
    assert world.marks["from a import x"] == (True, False)
    world.write("a.toml", "t = {a = 1}\n")
    world.run(ops.SetKey("a.toml", "t.a", 1), gen="other")
    world.run(ops.SetKey("a.toml", "t", {"a": 1}), gen="third")
    assert world.marks['{"a": 1}'] == (True, False)


def test_an_adopted_value_that_a_run_updated(world: World) -> None:
    world.write("a.toml", "n = 1\n")
    world.write("f.txt", "1\n")
    world.run(ops.SetKey("a.toml", "n", 1), ops.CreateFile("f.txt", "1\n"))
    world.run(ops.SetKey("a.toml", "n", 2), ops.CreateFile("f.txt", "2\n"))
    assert world.marks == {"2": (True, True), "f.txt": (True, True)}
    assert no_longer(world.run()) == ["f.txt", "a.toml: n = 2"]
    pruned = world.prune()
    reason = "there before joinwright, and replaced; remove it if you don't need it"
    assert left(pruned) == [("a.toml: n = 2", reason), ("f.txt", reason)]
    assert pruned.changes == ()
    assert not world.prune().found
    assert world.read("a.toml") == "n = 2\n"
    assert world.read("f.txt") == "2\n"


def test_overwriting_what_was_there(world: World) -> None:
    world.write("a.toml", "n = 1\nt = {a = 1, c = 3}\ns = 5\n")
    world.write("f.txt", "mine\n")
    world.write("m.py", "def f(): ...\n")
    plan = [
        ops.SetKey("a.toml", "n", 2),
        ops.SetKey("a.toml", "t", {"a": 2, "b": 2}),
        ops.SetKey("a.toml", "s", {"a": 1}),
        ops.CreateFile("f.txt", "ours\n"),
        ops.InsertInto("m.py", Module(), "def f(): return 1"),
    ]
    world.run(*plan, on_hand_edit="overwrite")
    assert world.marks == {
        "2": (True, True),
        '{"a": 2, "b": 2}': (("a",), True),
        '{"a": 1}': (True, True),
        "f.txt": (True, True),
        "def f(): return 1": (True, True),
    }
    world.run()
    pruned = world.prune()
    assert [what for what, _ in left(pruned)] == [
        "a.toml: n = 2",
        'a.toml: s = {"a": 1}',
        "a.toml: t.a = 2",
        "f.txt",
        "m.py: function 'f'",
    ]
    assert world.read("a.toml") == "n = 2\nt = {a = 2}\ns = {a = 1}\n"
    assert world.recorded == []


def test_overwriting_joinwrights_own_marks_nothing(world: World) -> None:
    plan = [ops.CreateFile("f.txt", "ours\n"), ops.SetKey("a.toml", "n", 2)]
    world.write("a.toml", "")
    world.run(*plan)
    world.write("f.txt", "changed\n")
    world.write("a.toml", "n = 3\n")
    world.run(*plan, on_hand_edit="overwrite")
    assert world.marks == {"f.txt": (False, False), "2": (False, False)}
    world.write("a.toml", "n = 4\n")
    world.run(plan[1], gen="other", on_hand_edit="overwrite")
    assert world.marks["2"] == (False, False)


def test_taking_over_a_value_takes_over_its_mark(world: World) -> None:
    world.write("a.toml", "n = 1\n")
    world.run(ops.SetKey("a.toml", "n", 1), gen="first")
    world.run(ops.SetKey("a.toml", "n", 2), gen="second", on_hand_edit="overwrite")
    assert world.marks == {"2": (True, True)}


def test_the_mark_goes_if_its_removed_and_made_again(world: World) -> None:
    world.write("a.toml", "n = 1\n")
    world.write("f.txt", "f\n")
    plan = [ops.SetKey("a.toml", "n", 1), ops.CreateFile("f.txt", "f\n")]
    world.run(*plan)
    world.write("a.toml", "")
    (world.root / "f.txt").unlink()
    world.run(*plan, restore=True)
    assert world.marks == {"1": (False, False), "f.txt": (False, False)}


def test_dependencies_are_never_marked_nor_removed(world: World) -> None:
    before = '[project]\nname = "x"\ndependencies = ["a", "b"]\n'
    world.write("pyproject.toml", before)
    world.run(
        ops.AddDependency("pyproject.toml", "a>=1"),
        ops.AppendToArray("pyproject.toml", "project.dependencies", "b"),
        ops.AppendToArray("pyproject.toml", "project.optional-dependencies.x", "c"),
        ops.AppendToArray("pyproject.toml", "dependency-groups.dev", "d"),
        ops.AppendToArray("pyproject.toml", "build-system.requires", "e"),
    )
    text = world.read("pyproject.toml")
    assert set(world.marks.values()) == {(False, False)}
    assert "version = 1\n" in world.read(MANIFEST_PATH)
    assert len(no_longer(world.run())) == 5
    pruned = world.prune()
    assert {reason for _, reason in left(pruned)} == {
        "a dependency; remove it if the project doesn't use it"
    }
    assert len(pruned.left) == 5
    assert pruned.changes == ()
    assert not world.prune().found
    assert world.read("pyproject.toml") == text


def test_something_in_a_list_of_dependencies_that_is_no_requirement(world: World) -> None:
    world.write("pyproject.toml", "")
    group = {"include-group": "test"}
    world.run(ops.AppendToArray("pyproject.toml", "dependency-groups.dev", group))
    world.run()
    assert world.prune().left == ()
    assert world.read("pyproject.toml") == "[dependency-groups]\ndev = []\n"


def test_a_dependency_that_is_gone_already(world: World) -> None:
    world.write("pyproject.toml", '[project]\nname = "x"\ndependencies = []\n')
    world.run(ops.AddDependency("pyproject.toml", "a"))
    world.run()
    for text in ("[tool]\n", '[project]\nname = "x"\ndependencies = 1\n'):
        manifest = world.read(MANIFEST_PATH)
        world.write("pyproject.toml", text)
        assert world.prune().left == ()
        assert world.recorded == []
        world.write(MANIFEST_PATH, manifest)


def test_markers_the_user_placed_stay(world: World) -> None:
    source = "a\n# BEGIN joinwright:r\n# END joinwright:r\nb\n"
    world.write("a.txt", source)
    op = ops.ReplaceRegion("a.txt", "r", "x\n")
    world.run(op)
    assert world.marks == {"x\n": (("markers",), False)}
    filled = world.read("a.txt")
    world.run()
    world.prune()
    assert world.read("a.txt") == source
    world.run(op)
    assert world.read("a.txt") == filled
    changed = ops.ReplaceRegion("a.txt", "r", "y\n")
    world.run(changed)
    assert world.marks == {"y\n": (("markers",), False)}
    world.write("a.txt", source)
    world.run(changed, restore=True)
    assert world.marks == {"y\n": (("markers",), False)}
    world.write("a.txt", "a\nb\n")
    world.run(changed, restore=True)
    assert world.marks == {"y\n": (False, False)}


def test_markers_the_user_placed_that_two_runs_fill(world: World) -> None:
    source = "a\n# BEGIN joinwright:r\n# END joinwright:r\n"
    world.write("a.txt", source)
    op = ops.ReplaceRegion("a.txt", "r", "x\n")
    world.run(op)
    world.run(op, gen="other")
    world.run()
    world.run(gen="other")
    world.prune()
    assert world.read("a.txt") == source


def test_a_file_that_is_left_with_the_edits_that_belong_to_it(world: World) -> None:
    world.run(ops.CreateFile("a.py", "x = 1\n"), ops.AddImport("a.py", "os"))
    world.write("a.py", world.read("a.py") + "y = 1\n")
    world.run()
    pruned = world.prune()
    assert left(pruned) == [("a.py", CHANGED)]
    assert not pruned.manifest_updated
    assert world.recorded == ["a.py", "import os"]
    world.prune(keep=("a.py",))
    assert world.recorded == []


def test_several_live_edits_in_what_goes(world: World) -> None:
    world.write("a.toml", "")
    world.run(ops.SetKey("a.toml", "x", ["a"]))
    more = [ops.AppendToArray("a.toml", "x", value) for value in ("b", "c")]
    world.run(*more, gen="other")
    world.run()
    assert left(world.prune()) == [('a.toml: x = ["a"]', "other has edits in it")]


def test_a_region_that_was_there_with_its_content(world: World) -> None:
    source = "# BEGIN joinwright:r\nx\n# END joinwright:r\n"
    world.write("a.txt", source)
    world.run(ops.ReplaceRegion("a.txt", "r", "x\n"))
    assert world.run().warnings == ()
    assert world.read("a.txt") == source


def test_what_an_edit_finds_in_a_file_created_once(world: World) -> None:
    plan = [ops.CreateOnce(ops.CreateFile("a.py", "import os\n")), ops.AddImport("a.py", "os")]
    world.run(*plan, ops.AddImport("a.py", "re"))
    assert world.marks == {"import os": (True, False), "import re": (False, False)}
    assert no_longer(world.run(plan[0])) == ["a.py: import re"]
    world.prune()
    assert world.read("a.py") == "import os\n"


def test_an_edit_of_a_runs_own_file_is_part_of_it(world: World) -> None:
    file = ops.CreateFile("a.py", "import os\n")
    world.run(file, ops.AddImport("a.py", "os"), ops.AddImport("a.py", "re"))
    assert world.marks["import os"] == (False, False)
    assert world.run(file).warnings == ()
    assert world.recorded == ["a.py"]
    world.run(file, ops.AddImport("a.py", "re"))
    assert no_longer(world.run()) == ["a.py"]  # without a line for what's in it
    world.prune()
    assert world.recorded == []


def test_an_adopted_file_with_edits_that_were_not(world: World) -> None:
    world.write("a.py", "x = 1\n")
    world.run(ops.CreateFile("a.py", "x = 1\n"))
    world.run(ops.AddImport("a.py", "os"), gen="other")
    assert world.forget("other").left == ()
    assert world.read("a.py") == "x = 1\n"


# --- what's left, and why -----------------------------------------------------------------


def test_what_was_changed_by_hand_is_listed_every_time(world: World) -> None:
    plan = [ops.CreateFile("f.txt", "f\n"), ops.SetKey("a.toml", "n", 1)]
    world.write("a.toml", "")
    world.run(*plan)
    world.run()
    world.write("f.txt", "mine\n")
    world.write("a.toml", "n = 2\n")
    for _ in range(2):
        pruned = world.prune()
        assert left(pruned) == [("a.toml: n = 1", CHANGED), ("f.txt", CHANGED)]
        assert not pruned.manifest_updated
    with pytest.raises(HandEditError):
        world.run(*plan)
    world.run(*plan, on_hand_edit="keep")
    assert world.read("f.txt") == "mine\n"
    world.run()
    pruned = world.prune(keep=("f.txt",))
    assert pruned.kept == ("f.txt",)
    assert left(world.prune()) == [("a.toml: n = 1", CHANGED)]
    assert world.prune("a.toml").left == pruned.left
    with pytest.raises(OptionsError, match=r"nothing in f\.txt is marked"):
        world.prune("f.txt")


def test_an_import_that_is_still_used(world: World) -> None:
    world.write("m.py", "")
    world.run(ops.AddImport("m.py", "a", names=["x", "y"]))
    world.write("m.py", "from a import x, y\n\nx()\n")
    world.run()
    pruned = world.prune()
    assert left(pruned) == [(FROM_A + "x", "m.py uses x")]
    assert world.read("m.py") == "from a import x\n\nx()\n"
    assert world.recorded == ["from a import x"]
    world.write("m.py", "from a import x\n")
    assert world.prune().left == ()
    assert world.recorded == []


def test_what_cant_be_checked(world: World) -> None:
    world.write("m.py", "")
    world.write("a.toml", "")
    world.run(
        ops.AddImport("m.py", "os"),
        ops.SetKey("a.toml", "n", 1),
        ops.CreateFile("f.txt", "f\n"),
        ops.CreateFile("g.txt", "g\n"),
    )
    world.run()
    world.write("m.py", "import os\n(\n")
    (world.root / "a.toml").write_bytes(b"\xff")
    (world.root / "f.txt").write_bytes(b"\xff")
    (world.root / "g.txt").unlink()
    text = dumps(world.manifest)
    text += textwrap.dedent("""
        [[edits]]
        path = "m.py"
        op = "pkg:Op"
        fields = { x = 1 }
        run = { generator = "gen" }
        stale = true

        [[edits]]
        path = "h.py"
        op = "InsertInto"
        anchor = { kind = "Module" }
        code = "("
        run = { generator = "gen" }
        stale = true
    """)
    world.write(MANIFEST_PATH, text)
    world.write("h.py", "x = 1\n")
    pruned = world.prune()
    assert [reason for _, reason in left(pruned)] == [
        "it can't be read",
        "it can't be read",
        "it can't be checked",
        "it's of a kind that isn't installed, so it can't be checked",
        "m.py can't be parsed",
    ]
    assert len(world.recorded) == 5


def test_a_file_that_is_gone(world: World) -> None:
    world.write("m.py", "")
    world.run(ops.AddImport("m.py", "os"))
    world.run()
    (world.root / "m.py").unlink()
    pruned = world.prune()
    assert (pruned.left, pruned.changes, pruned.manifest_updated) == ((), (), True)


def test_a_region_that_other_code_needs(world: World) -> None:
    world.write("m.py", "def f():\n    # BEGIN joinwright:r\n    # END joinwright:r\n    pass\n")
    world.run(ops.ReplaceRegion("m.py", "r", "x = 1\n"))
    world.write("m.py", world.read("m.py").replace("    pass\n", ""))
    world.run()
    assert left(world.prune()) == [("m.py: region 'r'", "m.py wouldn't parse without it")]


def test_live_edits_of_other_kinds_in_the_file(world: World) -> None:
    world.write("pyproject.toml", '[project]\nname = "x"\ndependencies = []\n')
    world.run(ops.AddDependency("pyproject.toml", "a"), gen="other")
    before = world.read("pyproject.toml")
    world.run(ops.SetKey("pyproject.toml", "tool.x", {"a": 1}))
    unknown = """
[[edits]]
path = "pyproject.toml"
op = "pkg:Op"
fields = { x = 1 }
run = { generator = "other" }

[[edits]]
path = "pyproject.toml"
op = "InsertInto"
anchor = { kind = "pkg:Anchor" }
code = "x"
run = { generator = "other" }
"""
    world.write(MANIFEST_PATH, world.read(MANIFEST_PATH) + unknown)
    world.write("pyproject.toml", world.read("pyproject.toml").replace("a = 1", "a = 2"))
    world.run()
    assert left(world.prune()) == [('pyproject.toml: tool.x = {"a": 1}', CHANGED)]
    world.write("pyproject.toml", world.read("pyproject.toml").replace("a = 2", "a = 1"))
    assert world.prune().left == ()
    assert world.read("pyproject.toml") == before + "\n[tool]\n"


def test_code_for_a_file_without_a_backend(world: World) -> None:
    world.write("m.py", "")
    world.run(ops.InsertInto("m.py", Module(), "f()"))
    text = world.read(MANIFEST_PATH).replace('"m.py"', '"m.xyz"')
    other = text.replace('"gen"', '"other"').replace('"f()"', '"g()"').partition("[[edits]]")[2]
    world.write(MANIFEST_PATH, f"{text}\n[[edits]]{other}")
    world.write("m.xyz", "f()\n")
    world.run()
    assert left(world.prune()) == [("m.xyz: f()", "it can't be checked")]


def test_an_edit_whose_anchor_is_unknown_covers_only_itself(world: World) -> None:
    world.write("m.py", "")
    world.run(ops.InsertInto("m.py", Module(), "f()"))
    text = world.read(MANIFEST_PATH).replace('kind = "Module"', 'kind = "pkg:Anchor"')
    other = text.replace('"gen"', '"other"').replace('"f()"', '"g()"').partition("[[edits]]")[2]
    world.write(MANIFEST_PATH, f"{text}\n[[edits]]{other}")
    world.run()
    assert [reason for _, reason in left(world.prune())] == [
        "it's of a kind that isn't installed, so it can't be checked"
    ]


def test_a_region_in_a_file_that_doesnt_parse(world: World) -> None:
    world.write("m.py", "(\n")
    world.run(ops.ReplaceRegion("m.py", "r", "x = 1\n"))
    world.run()
    assert world.prune().left == ()
    assert world.read("m.py") == "(\n"


def test_an_edit_backend_that_cant_remove(
    world: World, install_package: Callable[..., None]
) -> None:
    install_package(
        "stamper",
        files={
            "stamper.py": """
            from dataclasses import dataclass

            from joinwright import Operation


            @dataclass(frozen=True)
            class Stamp(Operation):
                path: str
                text: str


            class StampBackend:
                name = "stamp"
                extensions = (".stamp",)

                def supports(self, op):
                    return isinstance(op, Stamp)

                def validate(self, source, path):
                    pass

                def apply(self, source, op):
                    return source if op.text in source else source + op.text
            """
        },
        entry_points={"stamp": "stamper:StampBackend"},
        group="joinwright.backends",
    )
    import stamper  # type: ignore[import-not-found]

    world.write("a.stamp", "")
    world.run(stamper.Stamp("a.stamp", "x\n"))
    world.run()
    assert left(world.prune()) == [
        ('a.stamp: Stamp { text = "x\\n" }', "the stamp edit backend can't remove it")
    ]


def test_a_run_that_makes_what_another_no_longer_does(world: World) -> None:
    world.write("m.py", "")
    world.run(ops.AddImport("m.py", "os"))
    world.run()
    world.run(ops.AddImport("m.py", "os"), gen="other")
    assert [edit.run.generator for edit in world.manifest.edits] == ["other"]
    assert world.marks == {"import os": (False, False)}


def test_a_key_that_another_table_doesnt_have(world: World) -> None:
    world.write("a.toml", "")
    world.run(ops.SetKey("a.toml", "x.b", 1))
    world.write("a.toml", "")
    world.run(ops.SetKey("a.toml", "x", {"a": 1}), gen="other")
    world.write("a.toml", "x = {a = 1, b = 1}\n")
    assert no_longer(world.run()) == ["a.toml: x.b = 1"]


def test_the_mark_of_one_key_of_a_table(world: World) -> None:
    world.write("a.toml", "x = {a = 1}\n")
    world.run(ops.SetKey("a.toml", "x", {"a": 2, "b": 1}), on_hand_edit="overwrite")
    assert world.marks['{"a": 2, "b": 1}'] == (("a",), True)
    world.run(ops.SetKey("a.toml", "x.a", 2), ops.SetKey("a.toml", "x.b", 1), gen="other")
    assert (world.marks["2"], world.marks["1"]) == ((True, False), (False, False))


def test_updating_a_value_that_another_run_adopted(world: World) -> None:
    world.write("a.toml", "n = 1\n")
    op = ops.SetKey("a.toml", "n", 1)
    world.run(op, options={"n": 1})
    world.run(op, options={"n": 2})
    head, *entries = world.read(MANIFEST_PATH).split("[[edits]]")
    entries[1] = entries[1].replace("adopted = true\n", "")  # as joinwright 0.2.0 writes it
    world.write(MANIFEST_PATH, "[[edits]]".join([head, *entries]))
    world.run(ops.SetKey("a.toml", "n", 2), options={"n": 2}, on_hand_edit="overwrite")
    assert world.marks["2"] == (True, True)


def test_forgetting_a_run_that_found_its_file(world: World) -> None:
    world.write("f.txt", "f\n")
    world.run(ops.CreateFile("f.txt", "f\n"))
    pruned = world.forget()
    assert (pruned.left, pruned.changes, world.recorded) == ((), (), [])


def test_a_folder_with_a_link_named_pycache_stays(world: World) -> None:
    world.write("cache/x.pyc", "")
    world.run(ops.CreateFile("a/b.py", "x = 1\n"))
    (world.root / "a/__pycache__").symlink_to(world.root / "cache")
    world.run()
    world.prune()
    assert (world.root / "a/__pycache__").is_symlink()
    assert (world.root / "cache/x.pyc").exists()


def test_a_file_that_cant_be_deleted(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.write("m.py", "")
    world.run(ops.CreateFile("f.txt", "f\n"), ops.AddImport("m.py", "os"))
    world.run()
    before = world.read(MANIFEST_PATH)

    def fail(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError("no")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", fail)
        with pytest.raises(WriteError, match="0 of 1 files were deleted before the failure"):
            world.prune()
    assert world.read(MANIFEST_PATH) == before
    assert world.read("m.py") == "import os\n"
    assert world.prune().left == ()


# --- projects from before ------------------------------------------------------------------


def _demo(*, extra: bool) -> list[Operation]:
    """The mockups' generator, which wrote ``manifests/0.2.0-extra.toml``."""
    plan: list[Operation] = [
        ops.AddImport("main.py", "app.routes", names=["users"]),
        ops.SetKey("pyproject.toml", "tool.mypy.strict", True),
    ]
    if extra:
        plan += [
            ops.CreateFile("extra/a.txt", "x\n"),
            ops.SetKey("pyproject.toml", "tool.extra.on", True),
            ops.AddImport("main.py", "os"),
            ops.AddImport("main.py", "json"),
            ops.AddDependency("pyproject.toml", "httpx"),
        ]
    return plan


def _project_from_0_2_0(world: World) -> None:
    """``import os`` was there before, which 0.2.0 didn't record."""
    world.write("main.py", "import os\nfrom app.routes import users\nimport json\n")
    world.write(
        "pyproject.toml",
        '[project]\nname = "x"\ndependencies = ["httpx"]\n\n'
        "[tool.mypy]\nstrict = true\n\n[tool.extra]\non = true\n",
    )
    world.write("extra/a.txt", "x\n")
    recorded = Path(__file__).parent / "manifests" / "0.2.0-extra.toml"
    world.write(MANIFEST_PATH, recorded.read_text())


@pytest.mark.parametrize("used", [True, False])
def test_a_project_made_with_0_2_0(world: World, used: bool) -> None:
    _project_from_0_2_0(world)
    if used:
        world.write("main.py", world.read("main.py") + "\nprint(os.name)\n")
    world.run(*_demo(extra=False), gen="demo", options={"extra": True})
    # An entry without marks counts as joinwright's, but an import in use stays.
    reasons = {what: reason for what, reason in left(world.prune())}
    assert ("main.py: import os" in reasons) == used
    assert ("import os" in world.read("main.py")) == used
    assert "import json" not in world.read("main.py")
    assert not (world.root / "extra").exists()


def test_entries_that_0_2_0_adds_to_a_newer_project(world: World) -> None:
    world.write("main.py", "import os\n")
    world.run(ops.AddImport("main.py", "json"), gen="new")
    assert "version = 1\n" in world.read(MANIFEST_PATH)  # so 0.2.0 still reads it
    entry = """
[[edits]]
path = "main.py"
op = "AddImport"
code = "import os"
run = { generator = "old" }
"""
    world.write(MANIFEST_PATH, world.read(MANIFEST_PATH) + entry)
    world.run(ops.AddImport("main.py", "os"), gen="new")
    assert world.marks["import os"] == (False, False)  # the other entry covers it


QUOTES = ops.InsertInto("m.py", Module(), 'SQL = """\nSELECT 1\n"""')


def test_code_that_ends_in_quotes_is_still_generated(world: World) -> None:
    world.write("m.py", "app = 1\n")
    world.run(QUOTES)
    text = world.read(MANIFEST_PATH)
    assert world.run(QUOTES).warnings == ()
    assert world.read(MANIFEST_PATH) == text
    world.run()
    assert world.prune().left == ()
    assert world.read("m.py") == "app = 1\n"


@pytest.mark.parametrize("again", [True, False])
def test_code_that_ends_in_quotes_from_0_2_0(world: World, again: bool) -> None:
    """0.2.0 recorded it wrong, and a second time, as no longer generated, on the next run."""
    recorded = Path(__file__).parent / "manifests" / "0.2.0-quotes.toml"
    world.write("m.py", f"app = 1\n{QUOTES.code}\n")
    world.write(MANIFEST_PATH, recorded.read_text())
    if again:
        assert world.run(QUOTES, gen="probe").warnings == ()
        assert world.prune().left == ()
        assert world.recorded == [QUOTES.code]
        assert world.marks == {QUOTES.code: (False, False)}
    world.run(gen="probe")
    assert world.prune().left == ()
    assert world.read("m.py") == "app = 1\n"
    assert world.recorded == []


# --- what's still used ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "code", "use", "name"),
    [
        ("m.py", "limiter = Limiter()", "\n\n@limiter.limit\ndef mine(): ...\n", "limiter"),
        ("m.py", "def go(): ...", "\n\ngo()\n", "go"),
        ("m.py", "class Go: ...", "\n\nx = Go()\n", "Go"),
        ("m.ts", "const limiter = f();", "limiter.go();\n", "limiter"),
        ("m.ts", "function go() {}", "go();\n", "go"),
        ("m.ts", "class Go {}", "new Go();\n", "Go"),
    ],
)
def test_a_definition_that_is_still_used(
    world: World, path: str, code: str, use: str, name: str
) -> None:
    app = "app = 1\n" if path == "m.py" else "const app = 1;\n"
    world.write(path, app)
    op = ops.InsertInto(path, Module(), code)
    world.run(op)
    made = world.read(path) + use
    world.write(path, made)
    world.run()
    ((_, reason),) = left(world.prune())
    assert reason == f"{path} uses {name}"
    assert world.read(path) == made
    assert world.recorded == [code]
    world.write(path, made.removesuffix(use))
    assert world.prune().left == ()
    assert world.read(path) == app


@pytest.mark.parametrize("path", ["m.py", "m.ts"])
def test_a_definition_that_a_live_edit_uses(world: World, path: str) -> None:
    world.write(path, "")
    code = "limiter = f()" if path == "m.py" else "const limiter = f();"
    use = "limiter.go()" if path == "m.py" else "limiter.go();"
    world.run(ops.InsertInto(path, Module(), code))
    world.run(ops.InsertInto(path, Module(), use), gen="other")
    world.run()
    assert [reason for _, reason in left(world.prune())] == [f"{path} uses limiter"]
    world.run(gen="other")
    assert world.prune().left == ()
    assert world.read(path) == ""


@pytest.mark.parametrize("path", ["m.py", "m.ts"])
def test_definitions_that_only_use_each_other_go_together(world: World, path: str) -> None:
    app = "app = 1\n" if path == "m.py" else "const app = 1;\n"
    world.write(path, app)
    codes = ["def {0}():\n    return {1}()", "function {0}() {{\n  return {1}();\n}}"]
    code = codes[path == "m.ts"]
    end = "" if path == "m.py" else ";"
    plan = [
        ops.InsertInto(path, Module(), code.format("a", "b")),
        ops.InsertInto(path, Module(), code.format("b", "a")),
        ops.InsertInto(path, Module(), code.format("own", "own")),
        ops.InsertInto(path, Module(), f"a(){end}"),
    ]
    world.run(*plan)
    world.run()
    # The user uses one of them, which needs the other.
    made = world.read(path)
    world.write(path, f"{made}b(){end}\n")
    assert [reason for _, reason in left(world.prune())] == [f"{path} uses a", f"{path} uses b"]
    assert "own" not in world.read(path)
    world.write(path, world.read(path).removesuffix(f"b(){end}\n").rstrip() + "\n")
    assert world.prune().left == ()
    assert world.read(path) == app


def test_an_import_that_a_definition_in_use_needs(world: World) -> None:
    world.write("m.py", "app = 1\n")
    world.run(
        ops.AddImport("m.py", "json"),
        ops.InsertInto("m.py", Module(), "def go():\n    return json"),
    )
    world.write("m.py", world.read("m.py") + "\n\ngo()\n")
    world.run()
    assert [reason for _, reason in left(world.prune())] == ["m.py uses go", "m.py uses json"]


def test_a_region_whose_code_is_still_used(world: World) -> None:
    world.write("m.py", "app = 1\n")
    world.run(ops.ReplaceRegion("m.py", "r", "limiter = f()\n"))
    made = world.read("m.py")
    world.write("m.py", made + "limiter()\n")
    world.run()
    assert [reason for _, reason in left(world.prune())] == ["m.py uses limiter"]
    world.write("m.py", made)
    assert world.prune().left == ()
    assert world.read("m.py") == "app = 1\n"


def test_a_region_with_a_part_of_something(world: World) -> None:
    text = "x = [\n    # BEGIN joinwright:r\n    # END joinwright:r\n]\n"
    world.write("m.py", text)
    world.run(ops.ReplaceRegion("m.py", "r", "*y,\n)(\n"[:4]))
    world.run()
    assert world.prune().left == ()
    assert world.read("m.py") == text


def test_folders_as_paths(world: World) -> None:
    files = [ops.CreateFile(path, "x\n") for path in ("a/b.txt", "a/c/d.txt", "ab.txt", "e/f.txt")]
    world.run(*files)
    world.run()
    with pytest.raises(OptionsError, match="nothing in a/c/x is marked"):
        world.prune("a/c/x")
    world.prune("a")
    assert world.recorded == ["ab.txt", "e/f.txt"]
    assert world.prune(keep=("e/",)).kept == ("e/f.txt",)
    assert (world.root / "e/f.txt").exists()
    assert world.prune(".").left == ()
    assert world.recorded == []
    assert not world.prune("./").found  # like prune without a path


# --- forget --prune ------------------------------------------------------------------------


def test_forgetting_and_removing_a_run(world: World) -> None:
    world.write("m.py", "import os\n")
    plan = [
        ops.CreateFile("both.txt", "b\n"),
        ops.AddImport("m.py", "a", names=["x"]),
        ops.AddImport("m.py", "os"),
    ]
    world.run(*plan, ops.CreateFile("one.txt", "1\n"))
    world.run(*plan, gen="other")
    pruned = world.forget(dry_run=True)
    assert [change.path for change in pruned.changes] == ["one.txt"]
    assert (world.root / "one.txt").exists()
    assert world.forget().left == ()
    assert world.read("m.py") == "import os\nfrom a import x\n"
    assert not (world.root / "one.txt").exists()
    assert {run.generator for run in world.manifest.files["both.txt"].runs} == {"other"}
    assert world.run(*plan, gen="other").changes == ()
    world.forget("other")
    assert world.read("m.py") == "import os\n"
    assert world.recorded == []


def test_forgetting_a_run_with_a_file_changed_by_hand(world: World) -> None:
    world.write("m.py", "")
    world.run(ops.CreateFile("f.txt", "f\n"), ops.AddImport("m.py", "os"))
    world.write("f.txt", "mine\n")
    pruned = world.forget()
    assert pruned.left == (Left("f.txt", CHANGED),)
    assert world.manifest.files["f.txt"].stale
    assert world.recorded == ["f.txt"]


# --- the command line ----------------------------------------------------------------------

type Cli = Callable[[str], tuple[int, str, str]]


@pytest.fixture
def cli(world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Cli:
    monkeypatch.chdir(world.root)

    def call(command: str) -> tuple[int, str, str]:
        code = main(command.split())
        out, err = capsys.readouterr()
        return code, out, err

    return call


def test_the_command(world: World, cli: Cli) -> None:
    assert cli("prune") == (
        0,
        "",
        "Nothing to prune: nothing is recorded in .joinwright/manifest.toml.\n",
    )
    world.write("main.py", "")
    plan = [
        ops.CreateFile("extra/a.txt", "x\n"),
        ops.CreateFile("b.txt", "x\n"),
        ops.AddImport("main.py", "json"),
        ops.AddImport("main.py", "re"),
    ]
    world.run(*plan, gen="demo")
    assert cli("prune") == (0, "", "Nothing to prune: everything recorded is still generated.\n")
    world.run(gen="demo")
    world.write("b.txt", "mine\n")
    world.write("main.py", world.read("main.py") + "json.dumps(1)\n")
    notes = (
        "\nNot removed:\n  b.txt (changed by hand)\n  main.py: import json (main.py uses json)\n"
    )
    hint = (
        "To keep a file as it is and not see it here again, run 'joinwright prune --keep PATH'.\n"
    )
    code, out, err = cli("prune --dry-run")
    assert (code, out.count("--- a/")) == (0, 2)
    assert err == notes + hint + (
        "Dry run: would delete 1 file and modify 1 file. Nothing was written.\n"
    )
    assert cli("prune") == (
        0,
        "deleted  extra/a.txt\nmodified main.py\n",
        f"{notes}{hint}Deleted 1 file and modified 1 file. Updated .joinwright/manifest.toml.\n",
    )
    assert cli("prune") == (0, "", f"{notes[1:]}{hint}Nothing was removed.\n")
    assert cli("prune --dry-run")[2].endswith(
        "Dry run: nothing would be removed. Nothing was written.\n"
    )
    assert cli("prune --keep b.txt") == (
        0,
        "",
        "Not removed:\n  main.py: import json (main.py uses json)\n"
        "Nothing was removed. Kept b.txt, which is no longer recorded."
        " Updated .joinwright/manifest.toml.\n",
    )
    assert cli("prune b.txt") == (
        2,
        "",
        "Error: Nothing in b.txt is marked as no longer generated\n",
    )


def test_forget_and_prune_on_the_command_line(world: World, cli: Cli) -> None:
    world.write("main.py", "")
    plan = [ops.CreateFile("b.txt", "x\n"), ops.AddImport("main.py", "json")]
    world.run(*plan, gen="route", options={"name": "a"})
    world.run(ops.CreateFile("c.txt", "x\n"), gen="route", options={"name": "b"})
    assert cli("forget --prune --dry-run route --name b")[2] == (
        "\nDry run: would delete 1 file. Nothing was written.\n"
    )
    assert cli("forget --prune route --name b") == (
        0,
        "deleted  c.txt\n",
        "\nForgot route --name b. Deleted 1 file. Updated .joinwright/manifest.toml.\n",
    )
    world.write("b.txt", "mine\n")
    assert cli("forget --prune route --name a") == (
        0,
        "modified main.py\n",
        "\nNot removed:\n  b.txt (changed by hand)\n"
        "Modified 1 file. Updated .joinwright/manifest.toml.\n"
        "What's left of route --name a is still recorded. To keep it, run"
        " 'joinwright forget route --name a'.\n",
    )
    assert "Skipped 1 run that no longer makes anything." in cli("regenerate")[2]
    assert cli("forget route --name a")[0] == 0
    assert world.recorded == []
    code, _, err = cli("forget --dry-run route")
    assert (code, "--dry-run only goes with --prune." in err) == (2, True)


def test_an_unknown_run(world: World) -> None:
    with pytest.raises(JoinwrightError):
        world.forget("nope")


# --- random plans --------------------------------------------------------------------------

PY = """\
import os
from a import x

# About L.
L = [1]


def f():
    # In f.
    return 1


f()
"""
TOML_TEXT = '# Top.\nn = 1\nl = ["a"]  # mine\n\n[t]\na = 1\n'
FOUND = "import re\n"
POOL: list[Operation] = [
    ops.AddImport("m.py", "a", names=["x"]),
    ops.AddImport("m.py", "a", names=["x", "y"]),
    ops.AddImport("m.py", "a", names=["y", "z"]),
    ops.AddImport("m.py", "os"),
    ops.AddImport("m.py", "json"),
    ops.InsertInto("m.py", Module(), "f()"),
    ops.InsertInto("m.py", Module(), "json.dumps(y)"),
    ops.InsertInto("m.py", Module(), "g = 1\nh = 2"),
    ops.InsertInto("m.py", Module(), "h = 2"),
    ops.InsertInto("m.py", Function("f"), "print(1)", position="start"),
    ops.InsertInto("m.py", Module(), "def k():\n    return 1", position="start"),
    ops.InsertInto("m.py", Module(), "k()"),
    ops.AppendToList("m.py", Variable("L"), "1"),
    ops.AppendToList("m.py", Variable("L"), "2"),
    ops.ReplaceRegion("m.py", "r", "r = 1\n"),
    ops.SetKey("a.toml", "n", 1),
    ops.SetKey("a.toml", "t.a", 1),
    ops.SetKey("a.toml", "t.b", {"c": 1, "d": 2}),
    ops.SetKey("a.toml", "t.b.c", 1),
    ops.SetKey("a.toml", "t.b.d", 2),
    ops.AppendToArray("a.toml", "l", "a"),
    ops.AppendToArray("a.toml", "l", "b"),
    ops.SetKey("a.toml", "u.v", 1),
    ops.CreateFile("found.py", FOUND),
    ops.CreateFile("sub/new.py", "import json\n"),
]

PLANS = st.lists(
    st.tuples(
        st.sampled_from(["one", "two"]), st.lists(st.sampled_from(range(len(POOL))), unique=True)
    ),
    min_size=1,
    max_size=5,
)


@settings(max_examples=60)
@given(runs=PLANS)
def test_random_plans_leave_everything_that_was_there(
    runs: list[tuple[str, list[int]]],
) -> None:
    with tempfile.TemporaryDirectory() as root:
        world = World(Path(root))
        before = {"m.py": PY, "a.toml": TOML_TEXT, "found.py": FOUND}
        for path, text in before.items():
            world.write(path, text)
        last: dict[str, list[Operation]] = {}
        for gen, chosen in runs:
            plan = [POOL[index] for index in chosen]
            try:
                world.run(*plan, gen=gen)
            except JoinwrightError:
                continue  # the two want something different, or an anchor is gone
            last[gen] = plan
            world.prune()
            now = {path: world.read(path) for path in before}
            for path, text in before.items():
                missing = [line for line in _pieces(text) if line not in now[path]]
                assert not missing, (path, now[path])
            # What each run still generates is there, and running it again changes nothing.
            for other, wanted in last.items():
                again = execute(Plan(wanted), root, dry_run=True, generator=other)
                assert (again.changes, again.warnings, again.skipped) == ((), (), ())
        for gen in last:
            world.run(gen=gen)
        assert world.prune().left == ()
        assert world.recorded == []
        assert _normal(world.read("m.py")) == _normal(PY)
        assert world.read("found.py") == FOUND
        assert not (world.root / "sub").exists()
        left_over = {"[t.b]", "[u]", "b = {}"}  # tables stay, also if they're empty
        lines = [line for line in world.read("a.toml").splitlines() if line not in left_over]
        assert _normal("\n".join(lines)) == _normal(TOML_TEXT)


def _pieces(text: str) -> list[str]:
    """What has to be in a file of the random plans, wherever something is added."""
    pieces = {"from a import x": "x", "L = [1]": "L = [1", 'l = ["a"]  # mine': 'l = ["a"'}
    return [pieces.get(line, line) for line in text.splitlines()]


def _normal(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip()]
