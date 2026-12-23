"""Regions through the engine: the file type's check, the manifest, and re-runs."""

import sys
from pathlib import Path
from typing import Any

import pytest

from joinwright import Operation, Plan, Result, execute, ops
from joinwright._manifest import MANIFEST_PATH, EditRecord, RunKey, Table, loads
from joinwright._records import describe_edit, op_of, record_of
from joinwright._status import status
from joinwright.errors import ConflictError, HandEditError, ParseError

ROUTES = "# BEGIN joinwright:routes\nx = 1\n# END joinwright:routes\n"


def run(root: Path, *plan_ops: Operation, **kwargs: Any) -> Result:
    kwargs.setdefault("generator", "api")
    return execute(Plan(plan_ops), root, dry_run=kwargs.pop("dry_run", False), **kwargs)


def routes(content: str = "x = 1\n", **kwargs: Any) -> ops.ReplaceRegion:
    return ops.ReplaceRegion("main.py", "routes", content, **kwargs)


def main(root: Path) -> str:
    return (root / "main.py").read_text()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "main.py").write_text("import os\n")
    return tmp_path


def test_a_region_is_added_recorded_and_updated(project: Path) -> None:
    result = run(project, routes())
    assert main(project) == "import os\n\n" + ROUTES
    assert result.diff.endswith("+# BEGIN joinwright:routes\n+x = 1\n+# END joinwright:routes\n")
    text = (project / MANIFEST_PATH).read_text()
    assert (
        '[[edits]]\npath = "main.py"\nop = "ReplaceRegion"\n'
        'anchor = { kind = "Region", id = "routes" }\ncode = """\nx = 1\n"""\n'
    ) in text
    assert [(entry.what, entry.state) for entry in status(project) or () if entry.what] == [
        ("region 'routes'", "ok")
    ]
    assert not run(project, routes()).has_changes
    result = run(project, routes("x = 2\n"))
    assert (result.warnings, main(project)) == ((), "import os\n\n" + ROUTES.replace("1", "2"))
    assert [edit.code for edit in loads((project / MANIFEST_PATH).read_text()).edits] == ["x = 2\n"]


def test_a_region_changed_by_hand_is_a_hand_edit(project: Path) -> None:
    run(project, routes())
    (project / "main.py").write_text(main(project).replace("x = 1", "x = 9"))
    with pytest.raises(HandEditError) as info:
        run(project, routes("x = 2\n"))
    assert "  main.py: region 'routes'\n" in str(info.value)
    result = run(project, routes("x = 2\n"), on_hand_edit="keep")
    assert result.warnings == (
        "kept your changes to main.py: region 'routes' instead of joinwright's new version.",
    )
    assert "x = 9" in main(project)
    run(project, routes("x = 2\n"), on_hand_edit="overwrite")
    assert main(project) == "import os\n\n" + ROUTES.replace("1", "2")


def test_a_region_removed_by_hand_is_skipped(project: Path) -> None:
    run(project, routes())
    (project / "main.py").write_text("import os\n")
    result = run(project, routes())
    assert [(item.what, item.reason) for item in result.skipped] == [
        ("region 'routes'", "removed by hand")
    ]
    assert main(project) == "import os\n"
    run(project, routes(), restore=True)
    assert main(project) == "import os\n\n" + ROUTES


def test_a_region_with_other_content_is_a_conflict(project: Path) -> None:
    (project / "main.py").write_text("import os\n" + ROUTES.replace("x = 1", "y = 2"))
    with pytest.raises(ConflictError, match=r"region 'routes' \(lines 2 to 4\) has other"):
        run(project, routes())
    run(project, routes(), on_hand_edit="overwrite")
    assert main(project) == "import os\n" + ROUTES


def test_markers_a_user_placed_are_filled(project: Path) -> None:
    (project / "main.py").write_text(
        "import os\n# BEGIN joinwright:routes\n# END joinwright:routes\n"
    )
    result = run(project, routes())
    assert main(project) == "import os\n" + ROUTES
    assert result.recorded == 0


def test_a_region_already_there_is_adopted(project: Path) -> None:
    (project / "main.py").write_text("import os\n" + ROUTES)
    assert run(project, routes()).recorded == 1


def test_the_file_type_checks_the_result(project: Path) -> None:
    with pytest.raises(ParseError) as info:
        run(project, routes("x = (\n"))
    assert str(info.value).startswith(
        "ReplaceRegion 'main.py': the edited file doesn't parse as a python file."
        " 'main.py' isn't valid Python: "
    )
    assert info.value.hint == "Check the content the generator gives ReplaceRegion."
    assert main(project) == "import os\n"


def test_a_file_edited_by_its_type_too_is_checked_strictly(project: Path) -> None:
    plan = (routes("x = (\n"), ops.AddImport("main.py", "sys"))
    with pytest.raises(ParseError, match=r"doesn't parse as a python file"):
        run(project, *plan)
    (project / "main.py").write_text("x = (\n")
    with pytest.raises(ParseError, match=r"^'main.py' isn't valid Python"):
        run(project, routes(), ops.AddImport("main.py", "sys"))


HELM = """\
apiVersion: v1
kind: ConfigMap
data:
{{- if .Values.enabled }}
  # BEGIN joinwright:env
  # END joinwright:env
{{- end }}
"""


@pytest.mark.parametrize(
    ("path", "source", "content"),
    [
        ("templates/cm.yaml", HELM, "LOG_LEVEL: info\n"),
        ("broken.py", "x = (\n", "y = 1\n"),
        ("pyproject.toml", 'name = "{{ cookiecutter.name }}\n', "a = 1\n"),
    ],
)
def test_a_file_that_doesnt_parse_as_its_type_can_have_regions(
    project: Path, path: str, source: str, content: str
) -> None:
    (project / path).parent.mkdir(parents=True, exist_ok=True)
    (project / path).write_text(source)
    run(project, ops.ReplaceRegion(path, "env", content))
    assert content in (project / path).read_text()


def test_a_yaml_region_doesnt_need_the_yaml_extra(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "ruamel.yaml", None)
    (project / "ci.yml").write_text("on: [push]\n")
    run(project, ops.ReplaceRegion("ci.yml", "jobs", "jobs: {}\n"))
    assert (project / "ci.yml").read_text() == (
        "on: [push]\n\n# BEGIN joinwright:jobs\njobs: {}\n# END joinwright:jobs\n"
    )


def test_regions_in_files_without_a_backend(project: Path) -> None:
    (project / "Dockerfile").write_text("FROM python:3.13\n")
    op = ops.ReplaceRegion("Dockerfile", "deps", "RUN uv sync --locked\n", position="start")
    run(project, op)
    assert (project / "Dockerfile").read_text() == (
        "# BEGIN joinwright:deps\nRUN uv sync --locked\n# END joinwright:deps\n\nFROM python:3.13\n"
    )


def test_a_region_record_round_trips() -> None:
    run_key = RunKey("api", ())
    op = ops.ReplaceRegion("a.txt", "r", "x\n", comment=("<!--", "-->"), position="start")
    record = record_of(op, run_key)
    assert record.anchor == Table.of({"kind": "Region", "id": "r", "comment": ("<!--", "-->")})
    assert op_of(record) == ops.ReplaceRegion("a.txt", "r", "x\n", comment=("<!--", "-->"))
    assert describe_edit(record) == "region 'r'"
    plain = record_of(ops.ReplaceRegion("a.py", "r", "x\n"), run_key)
    assert op_of(plain) == ops.ReplaceRegion("a.py", "r", "x\n")
    for anchor in (None, Table.of({"kind": "Module"}), Table.of({"kind": "Region", "id": 1})):
        assert (
            op_of(EditRecord("a.py", "ReplaceRegion", run_key, code="x\n", anchor=anchor)) is None
        )
    assert op_of(EditRecord("a.py", "ReplaceRegion", run_key, anchor=plain.anchor)) is None
