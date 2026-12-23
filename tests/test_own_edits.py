"""Plans in which an operation changes what an earlier one in the same plan did (ADR-0028)."""

from pathlib import Path

import pytest

from joinwright import Operation, Plan, execute, generator, ops
from joinwright._manifest import MANIFEST_PATH
from joinwright.anchors import Class, Function, Module, Statement, Variable
from joinwright.backends._base import ENTRY_POINT_GROUP
from joinwright.errors import PlanError
from joinwright.testing import Project
from tests.conftest import InstallPackage

FILES = {
    "a.py": "X = 1\n",
    "a.ts": "a();\n",
    "p.toml": '[project]\nname = "a"\n',
    "p.json": "{}\n",
    "p.yaml": "a: 1\n",
}


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(tmp_path, FILES)


def _generator(*plan_ops: Operation):  # type: ignore[no-untyped-def]
    return generator("own-edits")(lambda opts, ctx: Plan(plan_ops))


DISTURBED = {
    "code in a function": (
        ops.InsertInto("a.py", Module(), "def f():\n    pass"),
        ops.InsertInto("a.py", Function("f"), "x()"),
        "InsertInto (x()) changes what InsertInto (function 'f') put there",
    ),
    "a value in a list": (
        ops.InsertInto("a.py", Module(), "P = []"),
        ops.AppendToList("a.py", Variable("P"), "1"),
        "AppendToList (1 in P) changes what InsertInto (P = []) put there",
    ),
    "a statement between two": (
        ops.InsertInto("a.py", Module(), "b()\nc()"),
        ops.InsertInto("a.py", Statement("b()"), "d()", position="after"),
        None,
    ),
    "code in a TypeScript function": (
        ops.InsertInto("a.ts", Module(), "const f = () => {};"),
        ops.InsertInto("a.ts", Function("f"), "b();"),
        None,
    ),
    "a dependency in a table": (
        ops.SetKey("p.toml", "project.optional-dependencies", {"a": []}),
        ops.AddDependency("p.toml", "x>=1", key="project.optional-dependencies.a"),
        None,
    ),
    "a dependency in a list": (
        ops.SetKey("p.toml", "project.dependencies", []),
        ops.AddDependency("p.toml", "x>=1"),
        None,
    ),
    "a key in a table": (
        ops.SetKey("p.toml", "tool.x", {"a": 1}),
        ops.SetKey("p.toml", "tool.x.b", 2),
        "SetKey (tool.x.b) changes what SetKey (tool.x) put there",
    ),
    "a method in a class": (
        ops.InsertInto("a.py", Module(), "class A:\n    x = 1"),
        ops.InsertInto("a.py", Class("A"), "y = 2"),
        "InsertInto (y = 2) changes what InsertInto (class 'A') put there",
    ),
    "a value in a list in a table": (
        ops.SetKey("p.toml", "tool.x", {"a": [1]}),
        ops.AppendToArray("p.toml", "tool.x.a", 2),
        None,
    ),
    "a value in a JSON array": (
        ops.SetKey("p.json", "a", []),
        ops.AppendToArray("p.json", "a", 1),
        None,
    ),
    "a value in a YAML list": (
        ops.SetKey("p.yaml", "b", [1]),
        ops.AppendToArray("p.yaml", "b", 2),
        None,
    ),
    "code in a region": (
        ops.ReplaceRegion("a.py", "r", "P = []"),
        ops.AppendToList("a.py", Variable("P"), "1"),
        None,
    ),
}


@pytest.mark.parametrize(("first", "second", "message"), DISTURBED.values(), ids=DISTURBED)
def test_changing_an_own_edit_is_an_error_on_the_first_run(
    project: Project, first: Operation, second: Operation, message: str | None
) -> None:
    with pytest.raises(PlanError, match=r"the plan changes its own edit\.") as exc_info:
        project.run(_generator(first, second))
    if message is not None:
        assert message in str(exc_info.value)
    assert exc_info.value.hint == (
        "In the generator, make it one operation: give"
        f" {type(first).__name__} the finished code or value."
    )
    assert project.read(first.path) == FILES[first.path]
    assert not (project.root / MANIFEST_PATH).exists()


def test_the_message_names_the_edit_that_did_it(project: Project) -> None:
    plan_ops = (
        ops.InsertInto("a.py", Module(), "P = []"),
        ops.AddImport("a.py", "os"),
        ops.AppendToList("a.py", Variable("P"), "1"),
        ops.AddImport("a.py", "sys"),
    )
    with pytest.raises(PlanError) as exc_info:
        project.run(_generator(*plan_ops))
    assert str(exc_info.value) == (
        "'a.py': the plan changes its own edit. AppendToList (1 in P) changes what InsertInto"
        " (P = []) put there, and the next run would take that for a change made by hand."
    )


def test_a_file_created_once_is_edited_like_any_other(project: Project) -> None:
    create = ops.CreateOnce(ops.CreateFile("n.py", "P = []\n"))
    project.assert_idempotent(_generator(create, ops.AppendToList("n.py", Variable("P"), "1")))
    with pytest.raises(PlanError, match=r"^'n.py': the plan changes its own edit"):
        project.run(
            _generator(
                create,
                ops.InsertInto("n.py", Module(), "Q = []"),
                ops.AppendToList("n.py", Variable("Q"), "1"),
            )
        )


VALID = {
    "keys and values of their own": [
        ops.SetKey("p.toml", "tool.x.a", 1),
        ops.SetKey("p.toml", "tool.x.b", 2),
        ops.AppendToArray("p.toml", "tool.x.c", "d"),
        ops.AppendToArray("p.toml", "tool.x.c", "e"),
    ],
    "a file the plan creates": [
        ops.CreateFile("n.py", "P = []\n"),
        ops.InsertInto("n.py", Module(), "Q = []"),
        ops.AppendToList("n.py", Variable("Q"), "1"),
        ops.AppendToList("n.py", Variable("P"), "1"),
    ],
    "code next to inserted code": [
        ops.InsertInto("a.py", Module(), "b()"),
        ops.InsertInto("a.py", Statement("b()"), "c()", position="after"),
        ops.InsertInto("a.py", Module(), "def f(): pass"),
    ],
}


@pytest.mark.parametrize("plan_ops", VALID.values(), ids=VALID)
def test_plans_that_keep_their_edits(project: Project, plan_ops: list[Operation]) -> None:
    project.assert_idempotent(_generator(*plan_ops))


def test_it_is_an_error_without_a_generator_too(project: Project) -> None:
    first, second, _ = DISTURBED["a value in a list"]
    with pytest.raises(PlanError, match=r"the plan changes its own edit"):
        execute(Plan([first, second]), project.root, dry_run=True)


TEXT = """
from joinwright import Operation


class SetText(Operation):
    def __init__(self, path, text):
        self.path = path
        self.text = text


class TextBackend:
    name = "text"
    extensions = (".txt",)

    def supports(self, op):
        return isinstance(op, SetText)

    def apply(self, source, op):
        return op.text

    def validate(self, source, path):
        pass
"""


def test_an_operation_of_a_package_that_cannot_be_recorded(
    project: Project, install_package: InstallPackage
) -> None:
    install_package(
        "joinwright-text",
        files={"text_pkg.py": TEXT},
        entry_points={"text": "text_pkg:TextBackend"},
        group=ENTRY_POINT_GROUP,
    )
    from text_pkg import SetText  # type: ignore[import-not-found]

    (project.root / "a.txt").write_text("a\n")
    with pytest.raises(PlanError, match=r"SetText changes what SetText put there"):
        execute(
            Plan([SetText("a.txt", "b\n"), SetText("a.txt", "c\n")]), project.root, dry_run=True
        )


@pytest.mark.parametrize(
    ("first", "second", "message"),
    [
        (
            ops.SetKey("p.toml", "tool.a", 1),
            ops.SetKey("p.toml", "tool.a", 2, replace=True),
            "'p.toml': the plan has SetKey for tool.a twice, so the first has no effect.",
        ),
        (
            ops.ReplaceRegion("a.py", "r", "A = 1\n"),
            ops.ReplaceRegion("a.py", "r", "A = 2\n", replace=True),
            "'a.py': the plan has ReplaceRegion for region 'r' twice, so the first has no effect.",
        ),
        (
            ops.InsertInto("a.py", Module(), "def f():\n    a()"),
            ops.InsertInto("a.py", Module(), "def f():\n    b()", replace=True),
            "'a.py': the plan has InsertInto for function 'f' twice, so the first has no effect.",
        ),
    ],
)
def test_setting_the_same_thing_twice(
    project: Project, first: Operation, second: Operation, message: str
) -> None:
    with pytest.raises(PlanError) as exc_info:
        project.run(_generator(first, second))
    assert str(exc_info.value) == message
    assert exc_info.value.hint == "In the generator, keep only the last one."


def test_an_addition_that_a_later_edit_replaces(project: Project) -> None:
    plan_ops = (
        ops.AddDependency("p.toml", "x>=1"),
        ops.SetKey("p.toml", "project.dependencies", [], replace=True),
    )
    with pytest.raises(PlanError, match=r"the plan changes its own edit") as exc_info:
        project.run(_generator(*plan_ops))
    assert exc_info.value.hint == "In the generator, put AddDependency after SetKey."


# --- edits left out because of their order ---------------------------------------------

ADD = ops.AddDependency("q.toml", "fastapi>=1")
NO_PROJECT = "[tool.x]\na = 1\n"


@pytest.mark.parametrize(
    ("later", "described"),
    [
        (ops.SetKey("q.toml", "project", {"name": "n"}), "SetKey (project)"),
        (ops.SetKey("q.toml", "project.name", "n"), "SetKey (project.name)"),
    ],
)
def test_an_edit_that_comes_too_early(project: Project, later: Operation, described: str) -> None:
    project.write("q.toml", NO_PROJECT)
    before = ops.SetKey("q.toml", "tool.x.b", 1)
    after = ops.SetKey("q.toml", "tool.x.c", 1)
    with pytest.raises(PlanError) as exc_info:
        project.run(_generator(before, ADD, after, later))
    assert str(exc_info.value) == (
        "'q.toml': the plan's operations are in the wrong order. AddDependency (fastapi in"
        f" project.dependencies) can only be done after {described}, so this run would leave it"
        " out and the next one wouldn't."
    )
    assert exc_info.value.hint == "In the generator, put AddDependency after SetKey."
    assert project.read("q.toml") == NO_PROJECT


def test_an_edit_that_comes_before_the_file_is_written(project: Project) -> None:
    project.write("q.toml", NO_PROJECT)
    create = ops.CreateFile("q.toml", '[project]\nname = "n"\n')
    with pytest.raises(PlanError, match=r"can only be done after a later operation") as exc_info:
        project.run(_generator(ADD, create), on_hand_edit="overwrite")
    assert exc_info.value.hint == "In the generator, put AddDependency after that operation."


def test_an_edit_that_never_suits_the_project_is_a_warning(project: Project) -> None:
    project.write("q.toml", NO_PROJECT)
    result = project.run(_generator(ADD, ops.SetKey("q.toml", "tool.x.b", 1)))
    assert len(result.warnings) == 1
    assert result.warnings[0].startswith("didn't add fastapi to project.dependencies in q.toml")
