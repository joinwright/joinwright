import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from joinwright import FileChange, JoinwrightError, Operation, Plan, Result, Templates, execute, ops
from joinwright.errors import (
    ConflictError,
    PlanError,
    TemplateError,
    TemplateNotFoundError,
    UnsupportedOperationError,
)
from joinwright.testing import assert_snapshot
from tests.conftest import SNAPSHOTS

needs_posix = pytest.mark.skipif(sys.platform == "win32", reason="needs symlinks")


def _files(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


@pytest.fixture
def templates(tmp_path: Path) -> Templates:
    directory = tmp_path / "templates"
    directory.mkdir()
    (directory / "router.py.j2").write_text(
        'from fastapi import APIRouter\n\nrouter = APIRouter(prefix="{{ prefix }}")\n'
        "{% for route in routes %}\n\n\n"
        '@router.get("/{{ route }}")\n'
        "def {{ route }}() -> dict[str, str]:\n"
        '    return {"route": "{{ route }}"}\n'
        "{% endfor %}\n"
    )
    return Templates.from_directory(directory)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("")
    return root


def _plan(templates: Templates) -> Plan:
    return Plan(
        [
            ops.Render(
                "router.py.j2", "app/routes/invoices.py", prefix="/invoices", routes=["list", "get"]
            ),
            ops.CreateFile("app/routes/__init__.py", ""),
            ops.CreateFile("app/__init__.py", ""),  # already exists, identical: no-op
        ],
        templates=templates,
    )


def test_plan_diff_apply_and_rerun(project: Path, templates: Templates) -> None:
    """The Phase 1 "done when": build a plan, see the diff, apply it, re-run with no changes."""
    plan = _plan(templates)
    before = _files(project)

    preview = execute(plan, project, dry_run=True)
    assert_snapshot(preview.diff, SNAPSHOTS / "engine_router_plan.diff")
    assert preview.dry_run
    assert preview.changed_paths == ("app/routes/__init__.py", "app/routes/invoices.py")
    assert _files(project) == before  # a dry run writes nothing

    applied = execute(plan, project, dry_run=False)
    assert not applied.dry_run
    assert applied.diff == preview.diff
    assert applied.changes == preview.changes
    # A real run writes exactly the diffed changes.
    expected = dict(before)
    for change in applied.changes:
        assert change.after is not None
        expected[change.path] = change.after
    assert _files(project) == expected

    rerun = execute(plan, project, dry_run=False)
    assert rerun == Result(changes=(), diff="", dry_run=False)
    assert not rerun.has_changes
    assert _files(project) == expected


def test_result_properties() -> None:
    result = Result(changes=(FileChange("a", None, "x"),), diff="d", dry_run=True)
    assert result.has_changes
    assert result.changed_paths == ("a",)


def test_later_ops_see_earlier_ops(tmp_path: Path) -> None:
    plan = Plan([ops.CreateFile("a.txt", "a\n"), ops.CreateFile("a.txt", "a\n")])
    assert execute(plan, tmp_path, dry_run=True).changed_paths == ("a.txt",)
    conflicting = Plan([ops.CreateFile("a.txt", "a\n"), ops.CreateFile("a.txt", "b\n")])
    with pytest.raises(ConflictError):
        execute(conflicting, tmp_path, dry_run=True)


def test_create_file_over_different_content_is_a_conflict(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("mine\n")
    with pytest.raises(
        ConflictError,
        match=r"CreateFile 'a.txt': the file already exists with different content",
    ):
        execute(Plan([ops.CreateFile("a.txt", "generated\n")]), tmp_path, dry_run=False)
    assert (tmp_path / "a.txt").read_text() == "mine\n"


def test_create_file_ignores_line_ending_style(tmp_path: Path) -> None:
    (tmp_path / "win.txt").write_bytes(b"a\r\nb\r\n")
    result = execute(Plan([ops.CreateFile("win.txt", "a\nb\n")]), tmp_path, dry_run=False)
    assert not result.has_changes
    assert (tmp_path / "win.txt").read_bytes() == b"a\r\nb\r\n"


def test_render_over_different_content_names_render(project: Path, templates: Templates) -> None:
    (project / "app" / "routes").mkdir()
    (project / "app" / "routes" / "invoices.py").write_text("# hand written\n")
    with pytest.raises(ConflictError, match=r"^Render 'app/routes/invoices.py'"):
        execute(_plan(templates), project, dry_run=True)


def test_a_failing_op_writes_nothing(tmp_path: Path) -> None:
    (tmp_path / "b.txt").write_text("mine\n")
    plan = Plan([ops.CreateFile("a.txt", "a\n"), ops.CreateFile("b.txt", "theirs\n")])
    with pytest.raises(ConflictError):
        execute(plan, tmp_path, dry_run=False)
    assert _files(tmp_path) == {"b.txt": "mine\n"}


def test_render_without_templates_is_a_plan_error(tmp_path: Path) -> None:
    with pytest.raises(PlanError, match=r"Render 'out.py' uses template 'x.j2', but the plan"):
        execute(Plan([ops.Render("x.j2", "out.py")]), tmp_path, dry_run=True)


def test_template_errors_name_the_target_path(project: Path, templates: Templates) -> None:
    missing_var = Plan([ops.Render("router.py.j2", "r.py", prefix="/x")], templates=templates)
    with pytest.raises(TemplateError, match=r"^Render 'r.py': template 'router.py.j2': 'routes'"):
        execute(missing_var, project, dry_run=True)
    missing_template = Plan([ops.Render("ruoter.py.j2", "r.py")], templates=templates)
    with pytest.raises(TemplateNotFoundError, match=r"^Render 'r.py': .*'router.py.j2'"):
        execute(missing_template, project, dry_run=True)


class _Custom(Operation):
    path = "custom.txt"


class _NoPath(Operation):
    pass


def test_unknown_operations_are_unsupported(tmp_path: Path) -> None:
    with pytest.raises(
        UnsupportedOperationError,
        match=r"^_Custom 'custom.txt': no edit backend handles .txt files"
        r" \(backends handle: .cts, .json, .mts, .py, .pyi, .toml, .ts, .tsx, .yaml, .yml\)$",
    ):
        execute(Plan([_Custom()]), tmp_path, dry_run=True)
    with pytest.raises(UnsupportedOperationError, match=r"^_NoPath has no path"):
        execute(Plan([_NoPath()]), tmp_path, dry_run=True)


def test_missing_project_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(JoinwrightError, match=r"does not exist"):
        execute(Plan([]), tmp_path / "missing", dry_run=True)


def test_dry_run_is_required() -> None:
    with pytest.raises(TypeError):
        execute(Plan([]), ".")  # type: ignore[call-arg]


_content = st.text(alphabet=st.sampled_from(["a", "é", " ", "\n", "\r", "\t"]), max_size=30)


@given(files=st.dictionaries(st.sampled_from(["a.txt", "d/b.txt", "d/e/c.txt"]), _content))
def test_running_a_plan_twice_changes_nothing_the_second_time(
    tmp_path_factory: pytest.TempPathFactory, files: dict[str, str]
) -> None:
    root = tmp_path_factory.mktemp("idempotent")
    plan = Plan([ops.CreateFile(path, content) for path, content in files.items()])
    first = execute(plan, root, dry_run=False)
    assert first.changed_paths == tuple(sorted(files))
    second = execute(plan, root, dry_run=False)
    assert second.changes == ()
    assert second.diff == ""


@needs_posix
def test_same_file_through_a_link_conflicts(tmp_path: Path) -> None:
    (tmp_path / "link.txt").symlink_to("real.txt")  # dangling until the plan creates it
    plan = Plan([ops.CreateFile("real.txt", "one\n"), ops.CreateFile("link.txt", "two\n")])
    with pytest.raises(
        ConflictError,
        match=r"^CreateFile 'link.txt': .* content \('link.txt' is a link to 'real.txt'\)",
    ):
        execute(plan, tmp_path, dry_run=False)
    assert not (tmp_path / "real.txt").exists()


@needs_posix
def test_same_content_through_a_link_is_one_change(tmp_path: Path) -> None:
    (tmp_path / "link.txt").symlink_to("real.txt")
    plan = Plan([ops.CreateFile("real.txt", "one\n"), ops.CreateFile("link.txt", "one\n")])
    result = execute(plan, tmp_path, dry_run=False)
    assert result.changed_paths == ("real.txt",)
    assert result.diff.count("+++ ") == 1
    assert (tmp_path / "link.txt").is_symlink()
    assert (tmp_path / "real.txt").read_text() == "one\n"
