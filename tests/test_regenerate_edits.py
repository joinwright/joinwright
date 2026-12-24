"""Re-runs with the manifest: ADR-0017's rows E1 to E6 for edits."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from joinwright import Operation, Plan, Result, Templates, execute, ops
from joinwright._manifest import MANIFEST_PATH, Manifest, loads
from joinwright.anchors import Anchor, Class, Module, Variable
from joinwright.errors import ConflictError, HandEditError, PlanError

from .conftest import no_longer_generated

MAIN = "from fastapi import FastAPI\n\napp = FastAPI()\n\nROUTES = []\n"
IMPORT = ops.AddImport("main.py", "app.routes", ["invoices"])
INCLUDE = ops.InsertInto("main.py", Module(), "app.include_router(invoices.router)")
ROUTE = ops.AppendToList("main.py", Variable("ROUTES"), '"/invoices"')


def health(body: str) -> ops.InsertInto:
    return ops.InsertInto("main.py", Module(), f"def health():\n    {body}\n")


def run(root: Path, *plan_ops: Operation, **kwargs: Any) -> Result:
    kwargs.setdefault("generator", "route")
    return execute(Plan(plan_ops), root, dry_run=kwargs.pop("dry_run", False), **kwargs)


def manifest(root: Path) -> Manifest:
    return loads((root / MANIFEST_PATH).read_text())


def main(root: Path) -> str:
    return (root / "main.py").read_text()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "main.py").write_text(MAIN)
    return tmp_path


def test_e1_records_edits(project: Path) -> None:
    run(project, IMPORT, INCLUDE, ROUTE, options={"name": "invoices"})
    text = (project / MANIFEST_PATH).read_text()
    run_key = 'run = { generator = "route", options = { name = "invoices" } }'
    assert (
        "[[edits]]\n"
        'path = "main.py"\n'
        'op = "InsertInto"\n'
        'anchor = { kind = "Module" }\n'
        'position = "end"\n'
        'code = "app.include_router(invoices.router)"\n' + run_key
    ) in text
    assert 'op = "AddImport"\ncode = "from app.routes import invoices"\n' + run_key in text
    assert 'anchor = { kind = "Variable", name = "ROUTES" }\ncode = \'' not in text
    assert 'anchor = { kind = "Variable", name = "ROUTES" }\ncode = "\\"/invoices\\""' in text
    rerun = run(project, IMPORT, INCLUDE, ROUTE, options={"name": "invoices"})
    assert not rerun.has_changes
    assert not rerun.manifest_updated


def test_a_changed_statement_stays_with_a_warning(project: Path) -> None:
    run(project, ops.InsertInto("main.py", Module(), "x = f(1)"))
    result = run(project, ops.InsertInto("main.py", Module(), "x = f(1, 2)"))
    assert result.warnings == (no_longer_generated("route", "main.py: x = f(1)"),)
    assert main(project).endswith("x = f(1)\nx = f(1, 2)\n")


def test_an_edit_no_longer_generated_thats_gone_already_gives_no_warning(project: Path) -> None:
    run(project, ops.InsertInto("main.py", Module(), "x = f(1)"))
    (project / "main.py").write_text(MAIN)
    result = run(project, ops.InsertInto("main.py", Module(), "x = f(1, 2)"))
    assert result.warnings == ()
    assert len(manifest(project).edits) == 1


def test_removed_definitions_are_named_by_identity(project: Path) -> None:
    run(project, health("return 1"))
    (project / "main.py").write_text(MAIN)
    assert run(project, health("return 1")).warnings == (
        "skipped an edit removed by hand from main.py: function 'health'. Run with"
        " --restore to put it back.",
    )


def test_e2_adopts_edits_already_there(project: Path) -> None:
    (project / "main.py").write_text(MAIN + "app.include_router(invoices.router)\n")
    result = run(project, INCLUDE)
    assert not result.has_changes
    assert result.recorded == 1
    assert len(manifest(project).edits) == 1


def test_e6_a_removed_edit_is_skipped_with_one_warning(project: Path) -> None:
    run(project, INCLUDE, ROUTE)
    (project / "main.py").write_text(MAIN.replace("[]", '["/invoices"]'))
    warning = (
        "skipped an edit removed by hand from main.py: app.include_router(invoices.router)."
        " Run with --restore to put it back."
    )
    assert run(project, INCLUDE, ROUTE, dry_run=True).warnings == (warning,)
    first = run(project, INCLUDE, ROUTE)
    assert first.warnings == (warning,)
    assert not first.has_changes
    assert first.manifest_updated
    assert [edit.removed for edit in manifest(project).edits] == [False, True]
    assert run(project, INCLUDE, ROUTE).warnings == ()
    run(project, INCLUDE, ROUTE, restore=True)
    assert main(project).endswith("app.include_router(invoices.router)\n")
    assert not any(edit.removed for edit in manifest(project).edits)


def test_a_line_changed_by_hand_counts_as_removed(project: Path) -> None:
    run(project, INCLUDE)
    changed = MAIN + 'app.include_router(invoices.router, prefix="/v1")\n'
    (project / "main.py").write_text(changed)
    assert len(run(project, INCLUDE).skipped) == 1
    assert main(project) == changed  # not inserted a second time


def test_an_edit_put_back_by_hand_clears_the_mark(project: Path) -> None:
    run(project, INCLUDE)
    (project / "main.py").write_text(MAIN)
    run(project, INCLUDE)
    (project / "main.py").write_text(MAIN + "app.include_router(invoices.router)\n")
    assert run(project, INCLUDE).manifest_updated
    assert not manifest(project).edits[0].removed


def test_a_removed_anchor_counts_as_removed(project: Path) -> None:
    (project / "main.py").write_text("class A:\n    pass\n")
    op = ops.InsertInto("main.py", Class("A"), "x = 1")
    run(project, op)
    (project / "main.py").write_text("")
    assert run(project, op).skipped[0].reason == "removed by hand"


def test_e4_updates_a_definition_in_place(project: Path) -> None:
    run(project, health("return 1"), INCLUDE)
    run(project, health("return 2"), INCLUDE)
    assert "def health():\n    return 2\n\n\napp.include_router" in main(project)
    assert len(manifest(project).edits) == 2


def test_e5_a_definition_changed_by_hand(project: Path) -> None:
    run(project, health("return 1"))
    (project / "main.py").write_text(main(project).replace("return 1", "return 9"))
    with pytest.raises(HandEditError) as info:
        run(project, health("return 2"))
    assert str(info.value) == (
        "1 edit was changed by hand since joinwright made it, and the new output differs:\n"
        "  main.py: function 'health' (InsertInto at the end of the module)\n"
        "Nothing was written."
    )
    kept = run(project, health("return 2"), on_hand_edit="keep")
    assert kept.warnings == (
        "kept your changes to main.py: function 'health' (InsertInto at the end of the"
        " module) instead of joinwright's new version.",
    )
    assert kept.kept[0].what == "function 'health' (InsertInto at the end of the module)"
    run(project, health("return 2"), on_hand_edit="overwrite")
    assert "return 2" in main(project)
    assert "return 9" not in main(project)


def test_another_definition_is_another_edit(project: Path) -> None:
    run(project, health("return 1"))
    ready = ops.InsertInto("main.py", Module(), "def ready():\n    return 1\n")
    assert run(project, ready).warnings == (
        no_longer_generated("route", "main.py: function 'health'"),
    )


def test_e5_a_hand_edit_that_matches_is_recorded(project: Path) -> None:
    run(project, health("return 1"))
    (project / "main.py").write_text(main(project).replace("return 1", "return 2"))
    assert run(project, health("return 2")).manifest_updated
    assert not run(project, health("return 2")).manifest_updated


def test_e3_a_definition_joinwright_didnt_insert(project: Path) -> None:
    (project / "main.py").write_text(MAIN + "\n\ndef health():\n    return 0\n")
    with pytest.raises(ConflictError) as info:
        run(project, health("return 1"))
    assert info.value.hint == (
        "Rename or remove the existing 'health' in main.py and run again, or run with"
        " --overwrite to replace it."
    )
    run(project, health("return 1"), on_hand_edit="overwrite")
    assert main(project).endswith("def health():\n    return 1\n")


def test_hand_edits_and_conflicts_of_files_and_edits_are_listed(project: Path) -> None:
    run(project, health("return 1"), ops.CreateFile("a.txt", "a\n"))
    (project / "main.py").write_text(main(project).replace("return 1", "return 9"))
    (project / "a.txt").write_text("mine\n")
    (project / "b.py").write_text("def f():\n    pass\n")
    other = ops.InsertInto("b.py", Module(), "def f():\n    return 1\n")
    plan = (health("return 2"), ops.CreateFile("a.txt", "new\n"), other)
    with pytest.raises(HandEditError) as info:
        run(project, *plan)
    assert str(info.value).startswith(
        "2 files and edits were changed by hand since joinwright wrote them,"
    )
    assert "1 conflict with code this generator didn't write:\n  b.py: function 'f'" in str(
        info.value
    )
    assert info.value.paths == ("main.py", "a.txt")


def test_an_edit_no_longer_generated_is_warned_about_once(project: Path) -> None:
    run(project, INCLUDE, ROUTE)
    result = run(project, ROUTE)
    assert result.warnings == (
        no_longer_generated("route", "main.py: app.include_router(invoices.router)"),
    )
    assert run(project, ROUTE).warnings == ()
    assert not run(project, INCLUDE, ROUTE).warnings
    assert not any(edit.stale for edit in manifest(project).edits)


def test_edits_to_a_file_the_run_rewrites_are_applied_again(tmp_path: Path) -> None:
    templates = tmp_path / "templates"
    templates.mkdir()
    (templates / "m.py.j2").write_text("X = {{ x }}\n")
    project = tmp_path / "project"
    project.mkdir()

    def plan(x: int) -> Plan:
        render = ops.Render("m.py.j2", "m.py", x=x)
        insert = ops.InsertInto("m.py", Module(), "Y = 2")
        return Plan([render, insert], templates=Templates.from_directory(templates))

    execute(plan(1), project, dry_run=False, generator="gen")
    result = execute(plan(3), project, dry_run=False, generator="gen")
    assert result.warnings == ()
    assert (project / "m.py").read_text() == "X = 3\nY = 2\n"


@dataclass(frozen=True)
class Near(Anchor):
    name: str
    depth: int = 1
    within: Anchor | None = None

    def describe(self) -> str:
        return f"near {self.name}"


@dataclass(frozen=True)
class Stamp(Operation):
    path: str
    text: str
    where: Anchor
    tags: tuple[str, ...] = ()


def test_ops_that_cant_be_recorded_fail_before_anything_runs(project: Path) -> None:
    class Plain(Operation):
        path = "main.py"

    with pytest.raises(PlanError, match="operations from packages must be dataclasses"):
        run(project, ops.CreateFile("new.txt", "x\n"), Plain())
    with pytest.raises(PlanError, match=r"field 'text' can't be recorded.*: object"):
        run(project, Stamp("main.py", object(), Near("x")))  # type: ignore[arg-type]
    assert not (project / "new.txt").exists()


def test_code_laid_out_differently_is_the_same_edit(project: Path) -> None:
    run(project, INCLUDE)
    spaced = ops.InsertInto("main.py", Module(), "app.include_router( invoices.router )")
    result = run(project, spaced)
    assert result.warnings == ()
    assert not result.has_changes
    other = run(project, ops.InsertInto("main.py", Module(), "print(1)"))
    assert "route no longer generates this" in other.warnings[0]


def test_labels_for_before_and_after(project: Path) -> None:
    from joinwright.anchors import Statement

    def op(body: str) -> ops.InsertInto:
        code = f"def f():\n    {body}\n"
        return ops.InsertInto("main.py", Statement("app = FastAPI()"), code, position="after")

    run(project, op("return 1"))
    (project / "main.py").write_text(main(project).replace("return 1", "return 9"))
    with pytest.raises(HandEditError, match=r"function 'f' \(InsertInto after statement"):
        run(project, op("return 2"))


def test_a_missing_anchor_for_a_new_edit_is_an_error(project: Path) -> None:
    from joinwright.errors import AnchorNotFoundError

    run(project, INCLUDE)
    with pytest.raises(AnchorNotFoundError):
        run(project, ops.InsertInto("main.py", Class("Nope"), "x = 1"))


def test_a_new_edit_to_a_deleted_file_is_skipped(project: Path) -> None:
    run(project, ops.CreateFile("m.py", ""))
    (project / "m.py").unlink()
    result = run(project, ops.CreateFile("m.py", ""), ops.InsertInto("m.py", Module(), "x = 1"))
    assert len(result.skipped) == 1


def test_package_conflicts_are_listed_by_what_they_insert(tmp_path: Path) -> None:
    from joinwright._manifest import RunKey
    from joinwright._regenerate import Regeneration
    from joinwright._setups import Setup
    from joinwright._workspace import Workspace
    from joinwright.backends._base import BackendRegistry

    class Refusing:
        name = "refusing"
        extensions = (".txt",)

        def supports(self, op: object) -> bool:
            return True

        def apply(self, source: str, op: object) -> str:
            raise ConflictError("no", hint=None)

        def validate(self, source: str, path: str) -> None:
            pass

    (tmp_path / "a.txt").write_text("")
    regen = Regeneration(
        Workspace(tmp_path),
        Setup(RunKey("gen")),
        on_hand_edit="stop",
        restore=False,
        registry=lambda: BackendRegistry([], entry_points=False),
    )
    assert regen.edit(Stamp("a.txt", "hi", Near("x")), Refusing()) is None
    regen.edit(Stamp("a.txt", "ho", Near("x")), Refusing())
    with pytest.raises(ConflictError) as info:
        regen.check()
    assert '  a.txt: Stamp { tags = [], text = "hi", where = { kind = "tests.' in str(info.value)


def test_anchors_and_values_that_cant_be_recorded(project: Path) -> None:
    class Loose(Anchor):
        def describe(self) -> str:
            return "loose"

    with pytest.raises(PlanError, match="anchors from packages must be dataclasses"):
        run(project, Stamp("main.py", "x", Loose()))
    with pytest.raises(PlanError, match="field 'depth' can't be recorded"):
        run(project, Stamp("main.py", "x", Near("x", depth=float("nan"))))  # type: ignore[arg-type]


def test_edits_no_longer_generated_that_cant_be_checked(project: Path) -> None:
    from joinwright._manifest import EditRecord, RunKey, Table, dumps

    (project / "main.py").write_text("class A:\n    pass\n")
    run(project, ops.InsertInto("main.py", Class("A"), "x = 1"), INCLUDE)
    (project / "main.py").write_text("")  # class A is gone
    records = (
        *manifest(project).edits,
        EditRecord("a.py", "pkg:Op", RunKey("route"), fields=Table.of({})),
        EditRecord("a.toml", "InsertInto", RunKey("route"), "x", Table.of({"kind": "Module"})),
        EditRecord("gone.py", "InsertInto", RunKey("route"), "y", Table.of({"kind": "Module"})),
    )
    (project / MANIFEST_PATH).write_text(dumps(Manifest({}, records)))
    (project / "a.toml").write_text("")
    warnings = run(project).warnings
    # Those in main.py, a.py and gone.py are gone.
    assert warnings == (no_longer_generated("route", "a.toml: x"),)
