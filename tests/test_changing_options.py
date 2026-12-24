"""Running a generator again with other options (ADR-0030)."""

import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from joinwright import Context, Generator, Operation, Plan, generator, ops
from joinwright._manifest import MANIFEST_PATH, Manifest, RunKey, loads
from joinwright._status import status
from joinwright.anchors import Class, Module, Variable
from joinwright.errors import AnchorError, ConflictError, GeneratorDefinitionError, HandEditError
from joinwright.testing import Project

from .conftest import no_longer_generated

MANIFESTS = Path(__file__).parent / "manifests"
PYPROJECT = '[project]\nname = "x"\nversion = "0"\n'


@dataclass
class DemoOptions:
    strict: bool = False


def demo_plan(opts: DemoOptions, ctx: Context) -> Plan:
    """The generator from the report that Phase 10 comes from."""
    plan: list[Operation] = [
        ops.SetKey("pyproject.toml", "tool.mypy.strict", opts.strict),
        ops.CreateFile("check.sh", f"#!/bin/sh\necho strict={opts.strict}\n"),
    ]
    if opts.strict:
        plan.append(ops.CreateFile("strict.txt", "on\n"))
    return Plan(plan)


demo = generator("demo", options=DemoOptions, identity=())(demo_plan)
undeclared_demo = generator("demo", options=DemoOptions)(demo_plan)

STRICT = {"strict": True}
NOT_STRICT = {"strict": False}


def manifest(project: Project) -> Manifest:
    return loads(project.read(MANIFEST_PATH))


def runs(project: Project) -> set[str]:
    recorded = manifest(project)
    keys = {run for record in recorded.files.values() for run in record.runs}
    return {run.describe() for run in keys | {edit.run for edit in recorded.edits}}


def states(project: Project) -> dict[str, str]:
    entries = status(project.root) or ()
    return {f"{entry.path}: {entry.what}": entry.state for entry in entries}


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(tmp_path, {"pyproject.toml": PYPROJECT})


# --- turning an option on and off ------------------------------------------------------


@pytest.mark.parametrize("remove", [True, False])
def test_on_off_and_on_again(project: Project, remove: bool) -> None:
    project.run(demo)
    on = project.run(demo, options=STRICT)
    assert on.warnings == ()
    assert on.changed_paths == ("check.sh", "pyproject.toml", "strict.txt")
    assert "strict = true" in project.read("pyproject.toml")
    assert runs(project) == {"demo --strict"}

    off = project.run(demo, options=NOT_STRICT)
    assert off.warnings == (no_longer_generated("demo", "strict.txt"),)
    assert "strict = false" in project.read("pyproject.toml")
    assert project.read("strict.txt") == "on\n"
    assert runs(project) == {"demo"}

    if remove:
        (project.root / "strict.txt").unlink()
    again = project.run(demo, options=STRICT)
    assert again.warnings == ()
    assert again.skipped == ()
    assert project.read("strict.txt") == "on\n"
    assert set(states(project).values()) == {"ok"}
    project.assert_idempotent(demo, options=STRICT)


def test_a_removed_file_is_forgotten_by_the_next_run(project: Project) -> None:
    project.run(demo, options=STRICT)
    project.run(demo, options=NOT_STRICT)
    (project.root / "strict.txt").unlink()
    result = project.run(demo, options=NOT_STRICT)
    assert result.manifest_updated
    assert result.warnings == ()
    assert set(manifest(project).files) == {"check.sh"}


def test_a_file_deleted_while_its_wanted_stays_deleted(project: Project) -> None:
    project.run(demo, options=STRICT)
    (project.root / "check.sh").unlink()
    result = project.run(demo, options=NOT_STRICT)
    assert [skipped.path for skipped in result.skipped] == ["check.sh"]
    assert not (project.root / "check.sh").exists()


def test_a_value_changed_by_hand_stops_the_run(project: Project) -> None:
    project.run(demo)
    text = project.read("pyproject.toml").replace("false", '"mine"')
    project.write("pyproject.toml", text)
    before = project.read(MANIFEST_PATH)
    with pytest.raises(HandEditError, match=r"pyproject\.toml: tool\.mypy\.strict"):
        project.run(demo, options=STRICT)
    assert project.read("pyproject.toml") == text
    assert project.read(MANIFEST_PATH) == before


def test_a_file_changed_by_hand_stops_the_run(project: Project) -> None:
    project.run(demo)
    project.write("check.sh", "mine\n")
    with pytest.raises(HandEditError, match=r"check\.sh"):
        project.run(demo, options=STRICT)
    assert project.read("check.sh") == "mine\n"


# --- every op that edits ---------------------------------------------------------------


@dataclass
class ValueOptions:
    value: str = "1"


type MakeOp = Callable[[str], Operation]


def one_op(make: MakeOp, identity: Sequence[str] | None = ()) -> Generator[ValueOptions]:
    @generator("gen", options=ValueOptions, identity=identity)
    def gen(opts: ValueOptions, ctx: Context) -> Plan:
        return Plan([make(opts.value)])

    return gen


def key(path: str) -> MakeOp:
    return lambda value: ops.SetKey(path, "a.b", f"v{value}")


def region(path: str) -> MakeOp:
    return lambda value: ops.ReplaceRegion(path, "r", f"# v{value}\n", comment="#")


OWNING = [
    pytest.param("a.toml", "", key("a.toml"), id="SetKey-toml"),
    pytest.param("a.json", "{}\n", key("a.json"), id="SetKey-json"),
    pytest.param("a.yaml", "", key("a.yaml"), id="SetKey-yaml"),
    pytest.param("a.py", "x = 1\n", region("a.py"), id="ReplaceRegion-py"),
    pytest.param("a.toml", "x = 1\n", region("a.toml"), id="ReplaceRegion-toml"),
    pytest.param("a.yaml", "x: 1\n", region("a.yaml"), id="ReplaceRegion-yaml"),
    pytest.param(
        "a.ts",
        "const x = 1;\n",
        lambda value: ops.ReplaceRegion("a.ts", "r", f"// v{value}\n"),
        id="ReplaceRegion-ts",
    ),
    pytest.param(
        "a.py",
        "x = 1\n",
        lambda value: ops.InsertInto("a.py", Module(), f"def f():\n    return 'v{value}'\n"),
        id="InsertInto-py",
    ),
    pytest.param(
        "a.ts",
        "const x = 1;\n",
        lambda value: ops.InsertInto(
            "a.ts", Module(), f"function f() {{\n  return 'v{value}';\n}}\n"
        ),
        id="InsertInto-ts",
    ),
]


@pytest.mark.parametrize(("path", "before", "make"), OWNING)
def test_a_value_as_recorded_is_updated(
    tmp_path: Path, path: str, before: str, make: MakeOp
) -> None:
    project = Project(tmp_path, {path: before})
    gen = one_op(make)
    project.run(gen)
    result = project.run(gen, options={"value": "2"})
    assert result.warnings == ()
    assert "v2" in project.read(path)
    assert "v1" not in project.read(path)
    assert len(manifest(project).edits) == 1
    assert set(states(project).values()) == {"ok"}


@pytest.mark.parametrize(("path", "before", "make"), OWNING)
def test_a_value_changed_by_hand_is_kept_unless_told(
    tmp_path: Path, path: str, before: str, make: MakeOp
) -> None:
    project = Project(tmp_path, {path: before})
    gen = one_op(make)
    project.run(gen)
    mine = project.read(path).replace("v1", "mine")
    project.write(path, mine)
    with pytest.raises(HandEditError):
        project.run(gen, options={"value": "2"})
    assert project.read(path) == mine
    kept = project.run(gen, options={"value": "2"}, on_hand_edit="keep")
    assert len(kept.kept) == 1
    assert project.read(path) == mine
    with pytest.raises(HandEditError):  # --keep doesn't make it joinwright's
        project.run(gen, options={"value": "2"})
    project.run(gen, options={"value": "2"}, on_hand_edit="overwrite")
    assert "v2" in project.read(path)
    assert set(states(project).values()) == {"ok"}


@pytest.mark.parametrize(("path", "before", "make"), OWNING)
def test_a_value_removed_by_hand_stays_removed(
    tmp_path: Path, path: str, before: str, make: MakeOp
) -> None:
    project = Project(tmp_path, {path: before})
    gen = one_op(make)
    project.run(gen)
    project.write(path, before)
    result = project.run(gen, options={"value": "2"})
    assert len(result.skipped) == 1
    assert project.read(path) == before
    project.run(gen, options={"value": "3"}, restore=True)
    assert "v3" in project.read(path)
    assert len(manifest(project).edits) == 1


ADDING = [
    pytest.param(
        "a.py", "x = 1\n", lambda v: ops.AddImport("a.py", "m", [f"v{v}"]), id="AddImport-py"
    ),
    pytest.param(
        "a.ts",
        "const x = 1;\n",
        lambda v: ops.AddImport("a.ts", "./m", [f"v{v}"]),
        id="AddImport-ts",
    ),
    pytest.param(
        "a.py",
        "x = 1\n",
        lambda v: ops.InsertInto("a.py", Module(), f"f('v{v}')"),
        id="InsertInto-py",
    ),
    pytest.param(
        "a.ts",
        "const x = 1;\n",
        lambda v: ops.InsertInto("a.ts", Module(), f"f('v{v}');"),
        id="InsertInto-ts",
    ),
    pytest.param(
        "a.py",
        "L = []\n",
        lambda v: ops.AppendToList("a.py", Variable("L"), f"'v{v}'"),
        id="AppendToList-py",
    ),
    pytest.param(
        "a.ts",
        "const L = [];\n",
        lambda v: ops.AppendToList("a.ts", Variable("L"), f"'v{v}'"),
        id="AppendToList-ts",
    ),
    pytest.param(
        "a.toml", "", lambda v: ops.AppendToArray("a.toml", "a.b", f"v{v}"), id="AppendToArray-toml"
    ),
    pytest.param(
        "a.json",
        "{}\n",
        lambda v: ops.AppendToArray("a.json", "a.b", f"v{v}"),
        id="AppendToArray-json",
    ),
    pytest.param(
        "a.yaml", "", lambda v: ops.AppendToArray("a.yaml", "a.b", f"v{v}"), id="AppendToArray-yaml"
    ),
]


@pytest.mark.parametrize(("path", "before", "make"), ADDING)
def test_ops_that_own_nothing_add_next_to_the_old_one(
    tmp_path: Path, path: str, before: str, make: MakeOp
) -> None:
    project = Project(tmp_path, {path: before})
    gen = one_op(make)
    project.run(gen)
    result = project.run(gen, options={"value": "2"})
    [warning] = result.warnings
    assert "v1" in warning
    assert "gen no longer generates this, and it's still in the project:\n  a." in warning
    assert "v1" in project.read(path)
    assert "v2" in project.read(path)
    project.assert_idempotent(gen, options={"value": "2"})

    # Removed as the warning says, it's made again when it's wanted again.
    project.write(path, before)
    again = project.run(gen, options={"value": "1"})
    assert "v1" in project.read(path)
    assert [skipped.what for skipped in again.skipped] == []


@pytest.mark.parametrize("path", ["a.py", "a.ts"])
def test_an_import_of_a_name_from_elsewhere_replaces_the_old_one(tmp_path: Path, path: str) -> None:
    project = Project(tmp_path, {path: ""})
    gen = one_op(lambda value: ops.AddImport(path, f".v{value}", ["n"]))
    project.run(gen)
    before = project.read(path)
    assert project.run(gen, options={"value": "2"}).warnings == ()
    assert project.read(path) == before.replace("v1", "v2")


def test_a_dependency_is_never_changed(project: Project) -> None:
    gen = one_op(lambda value: ops.AddDependency("pyproject.toml", f"fastapi>={value}"))
    project.run(gen)
    before = project.read("pyproject.toml")
    result = project.run(gen, options={"value": "2"})
    assert result.warnings == ()
    assert project.read("pyproject.toml") == before
    assert [edit.code for edit in manifest(project).edits] == ['"fastapi>=2"']


# --- options left out ------------------------------------------------------------------


@dataclass
class KitOptions:
    docs: bool = False
    ci: bool = True
    level: int = 1
    tags: list[str] = field(default_factory=list)


@generator("kit", options=KitOptions, identity=())
def kit(opts: KitOptions, ctx: Context) -> Plan:
    return Plan([ops.CreateFile("kit.txt", f"{opts}\n")])


def left_out(flag: str, run: str) -> str:
    return (
        f"this run leaves out {flag}, which {run} had, so that option is back to its default."
        " To change some options and keep the others, use 'joinwright regenerate kit'."
    )


def test_an_option_left_out_is_named(project: Project) -> None:
    before = {"docs": True, "ci": False, "level": 3, "tags": ["a", "b"]}
    project.run(kit, options=before)
    run = "kit --no-ci --docs --level 3 --tags a --tags b"
    result = project.run(kit, options={"level": 2})
    assert result.warnings == (
        left_out("--no-ci", run),
        left_out("--docs", run),
        left_out("--tags a --tags b", run),
    )
    assert project.run(kit, options={"level": 2}).warnings == ()


def test_an_option_given_at_its_default_is_not(project: Project) -> None:
    project.run(kit, options={"docs": True})
    assert project.run(kit, options={"docs": False}).warnings == ()


def test_an_options_instance_leaves_nothing_out(project: Project) -> None:
    project.run(kit, options={"docs": True})
    assert project.run(kit, options=KitOptions()).warnings == ()


def test_an_option_the_generator_no_longer_has_is_not_named(project: Project) -> None:
    project.run(kit, options={"docs": True})

    @generator("kit", options=DemoOptions, identity=())
    def newer(opts: DemoOptions, ctx: Context) -> Plan:
        return Plan([ops.CreateFile("kit.txt", "new\n")])

    assert project.run(newer).warnings == ()
    assert runs(project) == {"kit"}


# --- separate setups -------------------------------------------------------------------


@dataclass
class RouteOptions:
    name: str = "main"
    size: int = 1


def route_plan(opts: RouteOptions, ctx: Context) -> Plan:
    return Plan(
        [
            ops.CreateFile(f"{opts.name}.txt", f"{opts.size}\n"),
            ops.SetKey("pyproject.toml", ("tool", "routes", opts.name), opts.size),
            ops.SetKey("pyproject.toml", "tool.size", opts.size),
        ]
    )


route = generator("route", options=RouteOptions, identity=("name",))(route_plan)
undeclared_route = generator("route", options=RouteOptions)(route_plan)
app = generator("app", options=RouteOptions, identity=("name",))(route_plan)

USERS = {"name": "users"}
INVOICES = {"name": "invoices"}


def test_setups_stay_apart(project: Project) -> None:
    project.run(route, options=USERS)
    project.run(route, options=INVOICES)
    assert runs(project) == {"route --name users", "route --name invoices"}
    result = project.run(route, options=USERS | {"size": 2})
    assert result.warnings == (
        "updated tool.size in pyproject.toml, last set by route --name invoices.",
    )
    assert project.read("invoices.txt") == "1\n"
    assert "invoices = 1" in project.read("pyproject.toml")
    assert runs(project) == {"route --name users --size 2", "route --name invoices"}
    assert set(states(project).values()) == {"ok"}  # nothing looks changed by hand


def test_setups_that_disagree_take_turns_with_a_warning(project: Project) -> None:
    project.run(route, options=USERS)
    result = project.run(route, options=INVOICES | {"size": 2})
    assert result.warnings == (
        "updated tool.size in pyproject.toml, last set by route --name users.",
    )
    result = project.run(route, options=USERS)
    assert result.warnings == (
        "updated tool.size in pyproject.toml, last set by route --name invoices --size 2.",
    )
    assert set(states(project).values()) == {"ok"}


def test_a_shared_value_changed_by_hand_stops_every_setup(project: Project) -> None:
    project.run(route, options=USERS)
    text = project.read("pyproject.toml").replace("\nsize = 1", "\nsize = 9")
    project.write("pyproject.toml", text)
    with pytest.raises(HandEditError):
        project.run(route, options=USERS | {"size": 2})
    with pytest.raises(ConflictError, match="a value it didn't set"):
        project.run(route, options=INVOICES)
    assert project.read("pyproject.toml") == text


def test_an_identity_option_thats_not_recorded_is_its_default(project: Project) -> None:
    project.run(route)
    assert runs(project) == {"route"}
    text = project.read(MANIFEST_PATH)  # as if "main" wasn't the default yet
    explicit = '{ generator = "route", options = { name = "main" } }'
    project.write(MANIFEST_PATH, text.replace('{ generator = "route" }', explicit))
    result = project.run(route, options={"size": 2})
    assert result.warnings == ()
    assert runs(project) == {"route --size 2"}


def test_a_value_another_generator_set_is_a_conflict(project: Project) -> None:
    project.run(app, options=USERS)
    with pytest.raises(ConflictError) as info:
        project.run(route, options=INVOICES | {"size": 2})
    assert str(info.value) == (
        "SetKey 'pyproject.toml': tool.size is already 1, not 2:"
        " another generator, app --name users, set it."
    )
    assert info.value.hint == "Run with --overwrite to replace it with this run's output."
    project.run(route, options=INVOICES | {"size": 2}, on_hand_edit="overwrite")
    assert set(states(project).values()) == {"ok"}


def test_a_value_two_generators_agreed_on_does_not_change_silently(project: Project) -> None:
    project.run(app, options=USERS)
    project.run(route, options=INVOICES)
    with pytest.raises(ConflictError) as info:
        project.run(route, options=INVOICES | {"size": 2})
    assert "this run and app --name users both set it." in str(info.value)
    project.run(route, options=INVOICES | {"size": 2}, on_hand_edit="overwrite")
    assert set(states(project).values()) == {"ok"}


@pytest.mark.parametrize(("path", "before", "make"), OWNING)
def test_every_owned_value_has_one_owner(
    tmp_path: Path, path: str, before: str, make: MakeOp
) -> None:
    project = Project(tmp_path, {path: before})
    gen = one_op(make, identity=("value",))
    project.run(gen)
    result = project.run(gen, options={"value": "2"})
    [warning] = result.warnings
    assert warning.startswith("updated ")
    assert warning.endswith(f" in {path}, last set by gen.")
    assert runs(project) == {"gen --value 2"}
    assert set(states(project).values()) == {"ok"}


def test_a_restored_value_replaces_the_other_setups_record(tmp_path: Path) -> None:
    project = Project(tmp_path, {"a.toml": ""})
    gen = one_op(lambda value: ops.SetKey("a.toml", "a", 1), identity=("value",))
    project.run(gen)
    project.run(gen, options={"value": "2"})
    project.write("a.toml", "")
    newer = one_op(lambda value: ops.SetKey("a.toml", "a", 2), identity=("value",))
    project.run(newer, restore=True)
    assert project.read("a.toml") == "a = 2\n"
    assert runs(project) == {"gen"}


def test_a_restored_value_keeps_the_record_of_a_setup_that_agrees(tmp_path: Path) -> None:
    project = Project(tmp_path, {"a.toml": ""})
    gen = one_op(lambda value: ops.SetKey("a.toml", "a", 1), identity=("value",))
    project.run(gen)
    project.run(gen, options={"value": "2"})
    project.write("a.toml", "")
    project.run(gen, restore=True)
    assert runs(project) == {"gen", "gen --value 2"}
    assert set(states(project).values()) == {"ok"}


def test_a_rewritten_file_without_the_anchor(tmp_path: Path) -> None:
    @generator("gen", options=ValueOptions, identity=("value",))
    def gen(opts: ValueOptions, ctx: Context) -> Plan:
        file = ops.CreateFile("a.py", f"class {'A' if opts.value == '1' else 'B'}:\n    pass\n")
        return Plan([file, ops.InsertInto("a.py", Class("A"), "def f(self):\n    pass\n")])

    project = Project(tmp_path)
    project.run(gen)
    before = project.read(MANIFEST_PATH)
    with pytest.raises(AnchorError):
        project.run(gen, options={"value": "2"}, on_hand_edit="overwrite")
    assert project.read(MANIFEST_PATH) == before


def test_a_rewritten_file_drops_the_other_setups_record(tmp_path: Path) -> None:
    @generator("gen", options=ValueOptions, identity=("value",))
    def gen(opts: ValueOptions, ctx: Context) -> Plan:
        file = ops.CreateFile("a.toml", f"# {opts.value}\n")
        return Plan([file, ops.SetKey("a.toml", "a", opts.value)])

    project = Project(tmp_path)
    project.run(gen)
    project.run(gen, options={"value": "2"}, on_hand_edit="overwrite")
    assert runs(project) == {"gen --value 2"}
    assert set(states(project).values()) == {"ok"}


# --- generators that don't say ---------------------------------------------------------


def test_without_identity_the_message_covers_both_cases(project: Project) -> None:
    project.run(undeclared_route, options=USERS)
    with pytest.raises(ConflictError) as info:
        project.run(undeclared_route, options=INVOICES | {"size": 2})
    assert str(info.value) == (
        "SetKey 'pyproject.toml': tool.size is already 1, not 2:"
        " an earlier run, route --name users, set it."
    )
    assert info.value.hint == (
        "joinwright can't tell whether this run replaces the earlier one, because route doesn't"
        " say which options make a separate setup.\n"
        "If it does, change that run with 'joinwright regenerate route' and the flags to change."
        " Or add identity= to the @generator of route and run again: identity=() for one setup per"
        " project, or the names of the options that make a separate one.\n"
        "If both should stay, run with --overwrite to take this over; it's then recorded for this"
        " run only. (--dry-run --overwrite shows what it replaces.)"
    )


def test_adding_identity_as_the_message_says(project: Project) -> None:
    project.run(undeclared_demo)
    with pytest.raises(ConflictError, match="an earlier run, demo, set it"):
        project.run(undeclared_demo, options=STRICT)
    project.run(demo, options=STRICT)
    assert runs(project) == {"demo --strict"}


def test_taking_a_value_over_as_the_message_says(project: Project) -> None:
    project.run(undeclared_route, options=USERS)
    two = INVOICES | {"size": 2}
    project.run(undeclared_route, options=two, on_hand_edit="overwrite")
    assert set(states(project).values()) == {"ok"}
    project.assert_idempotent(undeclared_route, options=two)


def test_an_upgrade_that_changes_a_value_two_runs_hold(tmp_path: Path) -> None:
    project = Project(tmp_path, {"a.toml": ""})
    old = one_op(lambda value: ops.SetKey("a.toml", "a", 1), identity=None)
    new = one_op(lambda value: ops.SetKey("a.toml", "a", 2), identity=None)
    other = {"value": "2"}
    project.run(old)
    project.run(old, options=other)
    with pytest.raises(ConflictError) as info:
        project.run(new)
    assert str(info.value) == (
        "SetKey 'a.toml': a is already 1, not 2: this run and gen --value 2 both set it."
    )
    assert info.value.hint == (
        "If gen itself changed, 'joinwright regenerate gen' updates every run of it. If only this"
        " run should change, use --overwrite to take this over; it's then recorded for this run"
        " only."
    )
    project.run(new, on_hand_edit="overwrite")
    project.run(new, options=other)
    assert runs(project) == {"gen", "gen --value 2"}
    assert set(states(project).values()) == {"ok"}
    project.assert_idempotent(new)


def test_several_conflicts_name_the_runs_and_the_way_out(tmp_path: Path) -> None:
    def make(path: str, identity: Sequence[str] | None = None) -> Any:
        @generator("gen", options=ValueOptions, identity=identity)
        def gen(opts: ValueOptions, ctx: Context) -> Plan:
            return Plan([ops.SetKey(path, name, opts.value) for name in ("a", "b", "c")])

        return gen

    project = Project(tmp_path, {"a.toml": "", "b.toml": "c = 5\n"})
    gen = make("a.toml")
    project.run(gen)
    with pytest.raises(ConflictError) as info:
        project.run(gen, options={"value": "2"})
    assert str(info.value) == (
        "3 conflicts with what this run didn't write:\n"
        "  a.toml: a (set by gen)\n"
        "  a.toml: b (set by gen)\n"
        "  a.toml: c (set by gen)\n"
        "Nothing was written."
    )
    assert (info.value.hint or "").count("add identity=") == 1


def test_several_earlier_runs_are_all_named(tmp_path: Path) -> None:
    project = Project(tmp_path, {"a.toml": ""})
    same = one_op(lambda value: ops.SetKey("a.toml", "a", min(int(value), 3)), identity=None)
    project.run(same, options={"value": "3"})
    project.run(same, options={"value": "4"})
    with pytest.raises(ConflictError, match="earlier runs, gen --value 3 and gen --value 4, set"):
        project.run(same)


def test_the_authors_own_replace_still_replaces(tmp_path: Path) -> None:
    project = Project(tmp_path, {"a.toml": ""})
    gen = one_op(lambda value: ops.SetKey("a.toml", "a", value, replace=True), identity=None)
    project.run(gen)
    project.run(gen, options={"value": "2"})
    assert project.read("a.toml") == 'a = "2"\n'
    assert runs(project) == {"gen --value 2"}


# --- records ---------------------------------------------------------------------------


@pytest.mark.parametrize("options", [STRICT, NOT_STRICT])
@pytest.mark.parametrize("recorded", ["0.1.0-one-run", "0.1.0-two-runs"])
def test_a_project_made_with_0_1_0(
    project: Project, recorded: str, options: dict[str, bool]
) -> None:
    """The manifests were written by joinwright 0.1.0: ``run demo``, and then for the second
    ``run demo --strict --overwrite``."""
    strict = recorded == "0.1.0-two-runs"
    value = "true" if strict else "false"
    project.write("pyproject.toml", f"{PYPROJECT}\n[tool.mypy]\nstrict = {value}\n")
    project.write("check.sh", f"#!/bin/sh\necho strict={strict}\n")
    if strict:
        project.write("strict.txt", "on\n")
    (project.root / ".joinwright").mkdir()
    shutil.copy(MANIFESTS / f"{recorded}.toml", project.root / MANIFEST_PATH)
    result = project.run(demo, options=options)
    assert (no_longer_generated("demo", "strict.txt") in result.warnings) == (
        strict and options != STRICT
    )
    assert runs(project) == {"demo --strict" if options == STRICT else "demo"}
    assert len(manifest(project).edits) == 1
    assert set(states(project).values()) == {"ok"}
    project.assert_idempotent(demo, options=options)


def test_two_records_of_a_value_changed_by_hand(project: Project) -> None:
    project.run(undeclared_demo)
    project.run(undeclared_demo, options=STRICT, on_hand_edit="overwrite")
    old = project.read(MANIFEST_PATH)
    edit = old[old.index("[[edits]]") :]
    second = edit.replace('"true"', '"false"').replace(", options = { strict = true }", "")
    project.write(MANIFEST_PATH, f"{old}\n{second}")  # 0.1.0 left the first run's record
    assert len(manifest(project).edits) == 2
    project.write("pyproject.toml", project.read("pyproject.toml").replace("true", '"mine"'))
    with pytest.raises(HandEditError):
        project.run(demo)


def test_records_that_cant_be_checked_are_kept(tmp_path: Path) -> None:
    project = Project(tmp_path, {"a.toml": "", "a.py": ""})

    @generator("gen", options=ValueOptions, identity=())
    def gen(opts: ValueOptions, ctx: Context) -> Plan:
        if opts.value != "1":
            return Plan([])
        return Plan([ops.SetKey("a.toml", "a", 1), ops.InsertInto("a.py", Module(), "x = 1")])

    project.run(gen)
    text = project.read(MANIFEST_PATH)
    unknown = text.replace('op = "InsertInto"', 'op = "gone.package:Stamp"')
    project.write(MANIFEST_PATH, unknown)
    project.run(gen, options={"value": "2"})
    assert all(edit.stale for edit in manifest(project).edits)
    project.write("a.toml", "not toml")
    project.run(gen, options={"value": "2"})
    assert len(manifest(project).edits) == 2
    (project.root / "a.py").unlink()
    project.run(gen, options={"value": "2"})
    assert [edit.op for edit in manifest(project).edits] == ["SetKey"]


def test_recorded_code_that_isnt_valid_is_no_obstacle(tmp_path: Path) -> None:
    project = Project(tmp_path, {"a.py": ""})
    gen = one_op(lambda value: ops.InsertInto("a.py", Module(), f"x{value} = 1"))
    project.run(gen)
    project.write(MANIFEST_PATH, project.read(MANIFEST_PATH).replace("x1 = 1", "x1 = ("))
    result = project.run(gen, options={"value": "2"})
    assert "x2 = 1" in project.read("a.py")
    assert result.warnings == (no_longer_generated("gen", "a.py: x1 = ("),)


# --- declaring it ----------------------------------------------------------------------


def declare(identity: object, options: type[Any] | None = RouteOptions) -> Generator[Any]:
    make: Any = generator
    result: Generator[Any] = make("gen", options=options, identity=identity)(route_plan)
    return result


def test_identity_is_kept_as_a_tuple() -> None:
    assert declare(["name", "size"]).identity == ("name", "size")
    assert declare(()).identity == ()
    assert declare(None).identity is None
    assert declare((), options=None).identity == ()


@pytest.mark.parametrize(
    ("identity", "options", "message"),
    [
        ("name", RouteOptions, r"e\.g\. identity=\(\"name\",\), not 'name'"),
        (3, RouteOptions, "must be a list or tuple of option names"),
        ((3,), RouteOptions, "must be a list or tuple of option names"),
        (("nam",), RouteOptions, r"'nam', which isn't one of its options: name, size"),
        (("name",), None, r"'name', which isn't one of its options: \(none\)"),
    ],
)
def test_identity_must_name_options(
    identity: object, options: type[Any] | None, message: str
) -> None:
    with pytest.raises(GeneratorDefinitionError, match=message):
        declare(identity, options)


def test_a_run_key_describes_its_options() -> None:
    assert RunKey("gen").flags() == ""
    assert RunKey("gen", (("a_b", True), ("c", "x y"))).describe() == "gen --a-b --c 'x y'"


def test_a_file_that_cant_be_read_is_no_reason_to_stop(tmp_path: Path) -> None:
    project = Project(tmp_path, {"a.toml": ""})
    project.run(one_op(lambda value: ops.SetKey("a.toml", "a", 1), identity=()))
    (tmp_path / "a.toml").write_bytes(b"\xff")
    result = project.run(one_op(lambda value: ops.CreateFile("b.txt", ""), identity=()))
    assert result.warnings == (no_longer_generated("gen", "a.toml: a = 1"),)


def test_two_earlier_runs_and_a_file_that_cant_be_read(tmp_path: Path) -> None:
    project = Project(tmp_path, {"a.toml": ""})
    for value in ("1", "2"):
        old = one_op(lambda value: ops.SetKey("a.toml", "a", 1), identity=None)
        project.run(old, options={"value": value})
    assert len(manifest(project).edits) == 2
    (tmp_path / "a.toml").write_bytes(b"\xff")
    new = one_op(lambda value: ops.CreateFile("b.txt", ""), identity=())
    result = project.run(new, options={"value": "3"})
    assert result.warnings == (no_longer_generated("gen", "a.toml: a = 1"),)
