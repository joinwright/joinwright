"""The engine with operations that edit files: validation, errors and formatting."""

from dataclasses import dataclass
from pathlib import Path

import pytest

from joinwright import Operation, Plan, anchors, execute, ops
from joinwright.backends._base import ENTRY_POINT_GROUP
from joinwright.errors import ParseError, PlanError, UnsupportedOperationError
from joinwright.testing import assert_snapshot
from tests.conftest import SNAPSHOTS, InstallPackage

MAIN = '''\
"""The app."""

import os

# Created at import time.
app = os.environ.get("APP", "demo")
'''


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text(MAIN)
    return tmp_path


def test_edit_dry_run_apply_and_rerun(project: Path) -> None:
    plan = Plan(
        [
            ops.AddImport("app/main.py", "sys"),
            ops.AddImport("app/main.py", "app.routes", ["invoices", "users"]),
        ]
    )
    preview = execute(plan, project, dry_run=True)
    assert [(c.path, c.kind) for c in preview.changes] == [("app/main.py", "modify")]
    assert_snapshot(preview.diff, SNAPSHOTS / "edit_add_import.diff")
    assert (project / "app" / "main.py").read_text() == MAIN

    applied = execute(plan, project, dry_run=False)
    assert applied.diff == preview.diff
    assert (project / "app" / "main.py").read_text() == preview.changes[0].after

    again = execute(plan, project, dry_run=False)
    assert not again.has_changes


def test_edits_see_files_created_earlier_in_the_plan(tmp_path: Path) -> None:
    plan = Plan(
        [
            ops.CreateFile("pkg/__init__.py", '"""A package."""\n'),
            ops.AddImport("pkg/__init__.py", "os"),
        ]
    )
    result = execute(plan, tmp_path, dry_run=False)
    assert (tmp_path / "pkg" / "__init__.py").read_text() == '"""A package."""\n\nimport os\n'
    assert [c.kind for c in result.changes] == ["create"]


def test_editing_a_missing_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(
        PlanError, match=r"^AddImport 'app/main.py': the file doesn't exist, so it can't be edited$"
    ) as exc_info:
        execute(Plan([ops.AddImport("app/main.py", "os")]), tmp_path, dry_run=True)
    assert exc_info.value.hint == "Check the path, or create app/main.py first."


def test_syntax_errors_on_disk_fail_before_any_op_runs(project: Path) -> None:
    (project / "app" / "broken.py").write_text("def f(:\n")
    plan = Plan(
        [
            ops.CreateFile("app/new.txt", "made before the broken file is edited\n"),
            ops.AddImport("app/main.py", "sys"),
            ops.AddImport("app/broken.py", "os"),
        ]
    )
    with pytest.raises(ParseError, match=r"^'app/broken.py' isn't valid Python: line 1"):
        execute(plan, project, dry_run=False)
    assert not (project / "app" / "new.txt").exists()
    assert (project / "app" / "main.py").read_text() == MAIN


def test_unsupported_edits_fail_before_any_op_runs(project: Path) -> None:
    plan = Plan([ops.CreateFile("a.txt", "a\n"), ops.AddImport("notes.txt", "os")])
    with pytest.raises(UnsupportedOperationError, match=r"no edit backend handles .txt files"):
        execute(plan, project, dry_run=False)
    assert not (project / "a.txt").exists()


def test_files_are_tracked_by_real_path(project: Path) -> None:
    plan = Plan([ops.AddImport("app/main.py", "sys"), ops.AddImport("app/../app/main.py", "json")])
    result = execute(plan, project, dry_run=True)
    assert result.changed_paths == ("app/main.py",)
    assert "+import sys\n+import json\n" in result.diff


BROKEN = """
from dataclasses import dataclass

from joinwright import Operation


@dataclass(frozen=True)
class Break(Operation):
    path: str


class BreakingBackend:
    name = "breaking"
    extensions = (".py",)

    def supports(self, op):
        return isinstance(op, Break)

    def apply(self, source, op):
        return source + "def (\\n"

    def validate(self, source, path):
        from joinwright.backends._python_cst import parse

        parse(source, path)
"""


def test_output_that_does_not_parse_is_a_backend_bug(
    project: Path, install_package: InstallPackage
) -> None:
    install_package(
        "joinwright-breaking",
        files={"breaking_pkg.py": BROKEN},
        entry_points={"breaking": "breaking_pkg:BreakingBackend"},
        group=ENTRY_POINT_GROUP,
    )
    from breaking_pkg import Break  # type: ignore[import-not-found]

    with pytest.raises(
        ParseError,
        match=r"^Break 'app/main.py': the edited file doesn't parse; this is a bug in the"
        r" breaking edit backend\. 'app/main.py' isn't valid Python: line 7",
    ):
        execute(Plan([Break("app/main.py")]), project, dry_run=True)


@dataclass(frozen=True)
class _Unknown(Operation):
    path: str


def test_unknown_edits_name_the_operation(project: Path) -> None:
    with pytest.raises(
        UnsupportedOperationError, match=r"^_Unknown 'app/main.py': no edit backend supports"
    ):
        execute(Plan([_Unknown("app/main.py")]), project, dry_run=True)


# --- formatting edited files (ADR-0012) ------------------------------------------------


def _double_quotes(path: str, text: str) -> str:
    """A stand-in formatter: single quotes become double quotes."""
    return text.replace("'", '"')


def test_edits_to_an_unformatted_file_are_left_unformatted(project: Path) -> None:
    plan = Plan([ops.AddImport("app/main.py", "app.routes", ["invoices"])])
    # MAIN isn't "formatted" by this formatter, so formatting would change all of it.
    result = execute(plan, project, dry_run=False, formatter=lambda path, text: text.upper())
    assert result.warnings == (
        "left the changes to app/main.py unformatted: it isn't formatted the way"
        " [tool.joinwright.format] says, so formatting it would also change lines the plan"
        " didn't touch.",
    )
    assert "from app.routes import invoices\n" in (project / "app" / "main.py").read_text()


def test_edits_to_a_formatted_file_are_formatted(tmp_path: Path) -> None:
    (tmp_path / "main.py").write_text('import os\n\nNAME = "demo"\n')
    plan = Plan([ops.AddImport("main.py", "app.routes", ["invoices"])])
    calls: list[str] = []

    def formatter(path: str, text: str) -> str:
        calls.append(text)
        return text.replace("from app.routes import invoices", "from app.routes import (invoices)")

    result = execute(plan, tmp_path, dry_run=False, formatter=formatter)
    assert result.warnings == ()
    assert (tmp_path / "main.py").read_text() == (
        'import os\nfrom app.routes import (invoices)\n\nNAME = "demo"\n'
    )
    assert calls == [  # the original, to check it's formatted, then the edited text
        'import os\n\nNAME = "demo"\n',
        'import os\nfrom app.routes import invoices\n\nNAME = "demo"\n',
    ]
    # The re-run finds the import (formatted differently) and changes nothing.
    calls.clear()
    assert not execute(plan, tmp_path, dry_run=False, formatter=formatter).has_changes
    assert calls == []


def test_created_then_edited_files_are_formatted(tmp_path: Path) -> None:
    plan = Plan([ops.CreateFile("main.py", "x = 'a'\n"), ops.AddImport("main.py", "os")])
    result = execute(plan, tmp_path, dry_run=True, formatter=_double_quotes)
    assert result.changes[0].after == 'import os\n\nx = "a"\n'
    assert result.warnings == ()


def test_unchanged_files_are_not_formatted(project: Path) -> None:
    def formatter(path: str, text: str) -> str:
        raise AssertionError("not called")

    plan = Plan([ops.AddImport("app/main.py", "os")])
    assert not execute(plan, project, dry_run=True, formatter=formatter).has_changes


ROUTED = """\
from fastapi import FastAPI

from app.routes import health

ROUTERS = [
    health.router,
]

app = FastAPI()
"""


def test_a_plan_registering_a_router(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text(ROUTED)
    plan = Plan(
        [
            ops.CreateFile("app/routes/invoices.py", "router = object()\n"),
            ops.AddImport("app/main.py", "app.routes", ["invoices"]),
            ops.AppendToList("app/main.py", anchors.Variable("ROUTERS"), "invoices.router"),
            ops.InsertInto(
                "app/main.py",
                anchors.Statement("app = FastAPI()"),
                "for router in ROUTERS:\n    app.include_router(router)",
                position="after",
            ),
        ]
    )
    result = execute(plan, tmp_path, dry_run=False)
    assert_snapshot(result.diff, SNAPSHOTS / "edit_register_router.diff")
    assert not execute(plan, tmp_path, dry_run=False).has_changes


def test_anchors_a_backend_does_not_know_are_unsupported(project: Path) -> None:
    @dataclass(frozen=True)
    class Region(anchors.Anchor):
        def describe(self) -> str:
            return "region"

    op = ops.InsertInto("app/main.py", Region(), "x = 1", position="after")
    with pytest.raises(
        UnsupportedOperationError,
        match=r"^InsertInto 'app/main.py': no edit backend supports InsertInto on .py files"
        r" \(tried: python\)$",
    ):
        execute(Plan([op]), project, dry_run=True)
