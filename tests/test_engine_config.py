"""Config edits through the engine: one diff with code edits, the manifest, and re-runs."""

import re
from pathlib import Path
from typing import Any

import pytest

from joinwright import Operation, Plan, Result, execute, ops
from joinwright._manifest import MANIFEST_PATH, loads
from joinwright._status import status
from joinwright.anchors import Module
from joinwright.errors import ConflictError, HandEditError, ParseError

PYPROJECT = """\
[project]
name = "app"
dependencies = [
    "click>=8",
]

[tool.ruff]
line-length = 88  # keep in step with the editor
"""
LINE_LENGTH = ops.SetKey("pyproject.toml", "tool.ruff.line-length", 88)
FASTAPI = ops.AppendToArray("pyproject.toml", "project.dependencies", "fastapi")


def run(root: Path, *plan_ops: Operation, **kwargs: Any) -> Result:
    kwargs.setdefault("generator", "api")
    return execute(Plan(plan_ops), root, dry_run=kwargs.pop("dry_run", False), **kwargs)


def pyproject(root: Path) -> str:
    return (root / "pyproject.toml").read_text()


def length(value: int) -> ops.SetKey:
    return ops.SetKey("pyproject.toml", "tool.ruff.line-length", value)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT)
    (tmp_path / "main.py").write_text("import os\n")
    return tmp_path


def test_one_plan_edits_python_toml_json_yaml_and_a_region_in_one_diff(project: Path) -> None:
    (project / "Dockerfile").write_text("FROM python:3.13\n")
    (project / "package.json").write_text('{\n  "scripts": {\n    "build": "vite build"\n  }\n}\n')
    (project / "ci.yml").write_text("on: [push]\njobs:\n  test:\n    steps:\n      - run: make\n")
    plan = (
        ops.AddImport("main.py", "fastapi", ["FastAPI"]),
        ops.InsertInto("main.py", Module(), "app = FastAPI()"),
        FASTAPI,
        length(88),
        ops.SetKey("pyproject.toml", "tool.ruff.lint.select", ["E", "F"]),
        ops.SetKey("package.json", "scripts.api", "uvicorn main:app"),
        ops.AppendToArray("ci.yml", "jobs.test.steps", {"run": "pytest"}),
        ops.ReplaceRegion("Dockerfile", "deps", "RUN uv sync --locked\n"),
    )
    result = run(project, *plan)
    assert [change.path for change in result.changes] == [
        "Dockerfile",
        "ci.yml",
        "main.py",
        "package.json",
        "pyproject.toml",
    ]
    assert "+from fastapi import FastAPI\n" in result.diff
    assert '+    "fastapi",\n' in result.diff
    assert '+[tool.ruff.lint]\n+select = ["E", "F"]\n' in result.diff
    assert '-    "build": "vite build"\n+    "build": "vite build",\n+    "api":' in result.diff
    assert "       - run: make\n+      - run: pytest\n" in result.diff
    assert (
        "+# BEGIN joinwright:deps\n+RUN uv sync --locked\n+# END joinwright:deps\n" in result.diff
    )
    assert pyproject(project).startswith(PYPROJECT.replace('8",\n', '8",\n    "fastapi",\n'))
    records = loads((project / MANIFEST_PATH).read_text()).edits
    assert {record.path for record in records} == {
        "Dockerfile",
        "ci.yml",
        "main.py",
        "package.json",
        "pyproject.toml",
    }
    rerun = run(project, *plan)
    assert (rerun.has_changes, rerun.manifest_updated, rerun.warnings) == (False, False, ())


def test_config_edits_are_recorded_and_described(project: Path) -> None:
    run(project, FASTAPI, length(88), ops.SetKey("pyproject.toml", "tool.a", {"b": [1]}))
    text = (project / MANIFEST_PATH).read_text()
    assert (
        '[[edits]]\npath = "pyproject.toml"\nop = "AppendToArray"\n'
        'key = ["project", "dependencies"]\ncode = "\\"fastapi\\""\nrun = { generator = "api" }\n'
    ) in text
    assert 'op = "SetKey"\nkey = ["tool", "ruff", "line-length"]\ncode = "88"\n' in text
    assert 'op = "SetKey"\nkey = ["tool", "a"]\ncode = "{\\"b\\": [1]}"\n' in text
    assert {(entry.what, entry.state) for entry in status(project) or () if entry.what} >= {
        ('"fastapi" in project.dependencies', "ok"),
        ("tool.ruff.line-length = 88", "ok"),
        ('tool.a = {"b": [1]}', "ok"),
    }
    assert not run(project, FASTAPI, length(88)).has_changes


def test_a_new_value_replaces_the_one_joinwright_set(project: Path) -> None:
    run(project, length(88))
    result = run(project, length(100))
    assert result.warnings == ()
    assert "line-length = 100  # keep in step with the editor\n" in pyproject(project)
    edits = loads((project / MANIFEST_PATH).read_text()).edits
    assert [edit.code for edit in edits] == ["100"]


def test_a_value_changed_by_hand_is_a_hand_edit(project: Path) -> None:
    run(project, length(88))
    (project / "pyproject.toml").write_text(PYPROJECT.replace("88", "120"))
    # Named by key: neither the recorded 88 nor the new 100 is the user's value.
    with pytest.raises(HandEditError) as info:
        run(project, length(100))
    assert str(info.value) == (
        "1 edit was changed by hand since joinwright made it, and the new output differs:\n"
        "  pyproject.toml: tool.ruff.line-length\n"
        "Nothing was written."
    )
    kept = run(project, length(100), on_hand_edit="keep")
    assert kept.warnings == (
        "kept your changes to pyproject.toml: tool.ruff.line-length instead of joinwright's"
        " new version.",
    )
    assert [(item.path, item.what) for item in kept.kept] == [
        ("pyproject.toml", "tool.ruff.line-length")
    ]
    assert "line-length = 120" in pyproject(project)
    run(project, length(100), on_hand_edit="overwrite")
    assert "line-length = 100" in pyproject(project)


def test_a_different_value_already_there_is_a_conflict(project: Path) -> None:
    with pytest.raises(ConflictError, match=re.escape("is already 88, not 100")) as info:
        run(project, length(100))
    assert info.value.hint == (
        "Change or remove tool.ruff.line-length in pyproject.toml and run again, or run with"
        " --overwrite to replace it."
    )
    run(project, length(100), on_hand_edit="overwrite")
    assert "line-length = 100" in pyproject(project)


def test_config_edits_removed_by_hand_are_skipped(project: Path) -> None:
    run(project, FASTAPI, ops.SetKey("pyproject.toml", "tool.uv.package", True))
    (project / "pyproject.toml").write_text(PYPROJECT)
    result = run(project, FASTAPI, ops.SetKey("pyproject.toml", "tool.uv.package", True))
    assert result.warnings == (
        'skipped an edit removed by hand from pyproject.toml: "fastapi" in'
        " project.dependencies. Run with --restore to put it back.",
        "skipped an edit removed by hand from pyproject.toml: tool.uv.package = true. Run"
        " with --restore to put it back.",
    )
    assert pyproject(project) == PYPROJECT
    run(project, FASTAPI, restore=True)
    assert '"fastapi",' in pyproject(project)


def test_an_appended_value_no_longer_generated_stays(project: Path) -> None:
    run(project, FASTAPI)
    pinned = ops.AppendToArray("pyproject.toml", "project.dependencies", "fastapi>=0.115")
    result = run(project, pinned)
    assert result.warnings == (
        'pyproject.toml: "fastapi" in project.dependencies is no longer generated by api,'
        " but it's still in the file; remove it if the new code replaces it.",
    )


def test_a_toml_file_that_doesnt_parse_stops_the_plan_first(project: Path) -> None:
    (project / "pyproject.toml").write_text("[project\n")
    with pytest.raises(ParseError, match=r"^'pyproject.toml' isn't valid TOML: .*line 1"):
        run(project, ops.AddImport("main.py", "sys"), FASTAPI)
    assert (project / "main.py").read_text() == "import os\n"


def test_a_dict_with_its_keys_reordered_is_the_same_edit(project: Path) -> None:
    def server(value: dict[str, ops.ConfigValue]) -> ops.AppendToArray:
        return ops.AppendToArray("pyproject.toml", "tool.servers", value)

    run(project, server({"name": "a", "port": 1}))
    assert 'code = "{\\"name\\": \\"a\\", \\"port\\": 1}"' in (project / MANIFEST_PATH).read_text()
    result = run(project, server({"port": 1, "name": "a"}))
    assert (result.warnings, result.has_changes, result.manifest_updated) == ((), False, False)


# --- AddDependency: rows E1 to E6 of ADR-0017, by package name -------------------------


def depend(requirement: str) -> ops.AddDependency:
    return ops.AddDependency("pyproject.toml", requirement)


def test_a_dependency_is_recorded_and_a_rerun_is_silent(project: Path) -> None:
    run(project, depend("fastapi>=0.115"))
    text = (project / MANIFEST_PATH).read_text()
    assert (
        'op = "AddDependency"\nkey = ["project", "dependencies"]\ncode = "\\"fastapi>=0.115\\""\n'
    ) in text
    assert [(e.what, e.state) for e in status(project) or ()] == [
        ("fastapi in project.dependencies", "ok")
    ]
    rerun = run(project, depend("fastapi>=0.115"))
    assert (rerun.has_changes, rerun.manifest_updated, rerun.warnings) == (False, False, ())


def test_a_dependency_the_project_has_or_changed_is_left_alone(project: Path) -> None:
    run(project, depend("click>=9"))
    assert pyproject(project) == PYPROJECT
    run(project, depend("fastapi>=0.115"))
    pinned = pyproject(project).replace("fastapi>=0.115", "fastapi[standard]==0.120")
    (project / "pyproject.toml").write_text(pinned)
    assert run(project, depend("fastapi>=0.115"), depend("click>=9")).warnings == ()
    assert pyproject(project) == pinned


def test_a_generators_new_requirement_doesnt_change_the_projects(project: Path) -> None:
    run(project, depend("fastapi>=0.115"))
    before = pyproject(project)
    result = run(project, depend("fastapi>=0.200"))
    assert (result.has_changes, result.warnings) == (False, ())
    assert pyproject(project) == before
    edits = loads((project / MANIFEST_PATH).read_text()).edits
    assert [edit.code for edit in edits] == ['"fastapi>=0.200"']


def test_a_dependency_removed_by_hand_is_skipped(project: Path) -> None:
    run(project, depend("fastapi>=0.115"))
    (project / "pyproject.toml").write_text(PYPROJECT)
    assert run(project, depend("fastapi>=0.115")).warnings == (
        "skipped an edit removed by hand from pyproject.toml: fastapi in"
        " project.dependencies. Run with --restore to put it back.",
    )
    run(project, depend("fastapi>=0.115"), restore=True)
    assert '"fastapi>=0.115",' in pyproject(project)


def append(requirement: str) -> ops.AppendToArray:
    return ops.AppendToArray("pyproject.toml", "project.dependencies", requirement)


@pytest.mark.parametrize("by_hand", ["fastapi>=0.115", "fastapi[standard]==0.120"])
def test_moving_from_append_to_array_to_add_dependency(project: Path, by_hand: str) -> None:
    run(project, append("click>=8"), append("fastapi>=0.115"))
    text = pyproject(project).replace("fastapi>=0.115", by_hand)
    (project / "pyproject.toml").write_text(text)
    for _ in range(2):
        result = run(project, append("click>=8"), depend("fastapi>=0.115"))
        assert (result.has_changes, result.warnings) == (False, ())
    assert pyproject(project) == text
    edits = loads((project / MANIFEST_PATH).read_text()).edits
    assert sorted(edit.op for edit in edits) == ["AddDependency", "AppendToArray"]


def test_moving_to_add_dependency_doesnt_restore_what_was_removed(project: Path) -> None:
    run(project, append("fastapi>=0.115"))
    (project / "pyproject.toml").write_text(PYPROJECT)
    first = run(project, depend("fastapi>=0.115"))
    assert first.warnings == (
        'skipped an edit removed by hand from pyproject.toml: "fastapi>=0.115" in'
        " project.dependencies. Run with --restore to put it back.",
    )
    assert run(project, depend("fastapi>=0.115")).warnings == ()
    assert pyproject(project) == PYPROJECT
    run(project, depend("fastapi>=0.115"), restore=True)
    assert '"fastapi>=0.115",' in pyproject(project)


def test_append_and_depend_in_one_plan_keep_their_own_records(project: Path) -> None:
    for _ in range(2):
        assert run(project, append("fastapi"), depend("fastapi")).warnings == ()
    assert len(loads((project / MANIFEST_PATH).read_text()).edits) == 2


def test_a_dependency_no_longer_generated(project: Path) -> None:
    run(project, depend("fastapi>=0.115"), depend("click>=9"))
    # click>=8 is the project's own, so nothing suggests removing it.
    assert run(project).warnings == (
        "pyproject.toml: click in project.dependencies is no longer generated by api.",
        "pyproject.toml: fastapi in project.dependencies is no longer generated by api, but it's"
        " still in the file; remove it if the new code replaces it.",
    )


POETRY = '[tool.poetry]\nname = "app"\n\n[tool.poetry.dependencies]\nfastapi = "*"\n'
DYNAMIC = '[project]\nname = "app"\ndynamic = ["dependencies"]\n'
ADD_IT = (
    ' If the project doesn\'t depend on fastapi yet, add "fastapi>=0.115" where it keeps its'
    " dependencies."
)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (POETRY, "the file has no [project] table."),
        (DYNAMIC, 'project.dynamic lists "dependencies", so they\'re defined elsewhere.'),
    ],
)
def test_a_dependency_that_doesnt_suit_the_project_is_left_out(
    project: Path, text: str, reason: str
) -> None:
    (project / "pyproject.toml").write_text(text)
    plan = (
        ops.AddImport("main.py", "sys"),
        depend("fastapi>=0.115"),
        ops.CreateFile("new.py", "x = 1\n"),
    )
    warning = f"didn't add fastapi to project.dependencies in pyproject.toml: {reason}{ADD_IT}"
    first = run(project, *plan)
    assert set(first.changed_paths) == {"main.py", "new.py"}
    assert first.warnings == (warning,)
    assert "AddDependency" not in (project / MANIFEST_PATH).read_text()
    # It warns every time, whatever the flags: joinwright can't tell if it has been dealt with.
    flags: list[dict[str, Any]] = [
        {},
        {"on_hand_edit": "keep"},
        {"on_hand_edit": "overwrite"},
        {"restore": True},
        {"generator": None},
    ]
    for kwargs in flags:
        again = run(project, *plan, **kwargs)
        assert (again.has_changes, again.manifest_updated) == (False, False)
        assert again.warnings == (warning,)
    assert pyproject(project) == text
    # Once there's a list to add to, it's added.
    (project / "pyproject.toml").write_text('[project]\nname = "app"\n')
    assert run(project, *plan).warnings == ()
    assert '"fastapi>=0.115"' in pyproject(project)


def test_a_dependency_whose_list_became_dynamic(project: Path) -> None:
    run(project, depend("fastapi>=0.115"))
    manifest = (project / MANIFEST_PATH).read_text()
    (project / "pyproject.toml").write_text(DYNAMIC)
    assert [e.state for e in status(project) or ()] == ["removed by hand"]
    result = run(project, depend("fastapi>=0.115"))
    assert (result.has_changes, len(result.warnings)) == (False, 1)
    assert result.warnings[0].endswith(ADD_IT)
    assert (project / MANIFEST_PATH).read_text() == manifest


def test_the_warning_names_the_new_requirement_not_the_recorded_one(project: Path) -> None:
    run(project, depend("fastapi>=0.100"))
    (project / "pyproject.toml").write_text(DYNAMIC)
    result = run(project, depend("fastapi>=0.115"))
    assert len(result.warnings) == 1
    assert result.warnings[0].endswith(ADD_IT)


def test_a_dependency_left_out_of_a_file_the_plan_writes(project: Path) -> None:
    (project / "pyproject.toml").unlink()
    result = run(project, ops.CreateFile("pyproject.toml", POETRY), depend("fastapi>=0.115"))
    assert (pyproject(project), len(result.warnings)) == (POETRY, 1)
    assert "AddDependency" not in (project / MANIFEST_PATH).read_text()


def test_a_dependency_list_of_the_wrong_type_is_removed_by_hand(project: Path) -> None:
    run(project, depend("fastapi"))
    (project / "pyproject.toml").write_text('[project]\nname = "app"\ndependencies = "x"\n')
    assert [e.state for e in status(project) or ()] == ["removed by hand"]
    result = run(project, depend("fastapi"))
    assert (result.has_changes, len(result.warnings), len(result.skipped)) == (False, 1, 1)


def test_a_conflict_overwrite_cant_replace_doesnt_offer_it(project: Path) -> None:
    (project / "pyproject.toml").write_text('[project]\nname = "app"\ndependencies = "x"\n')
    with pytest.raises(ConflictError) as info:
        run(project, depend("fastapi"))
    assert info.value.hint == "Change project.dependencies in pyproject.toml and run again."
    # With other conflicts, the reason is listed, since --overwrite doesn't solve them all.
    name = ops.SetKey("pyproject.toml", "project.name", "api")
    with pytest.raises(ConflictError) as info:
        run(project, name, append("fastapi"))
    assert str(info.value) == (
        "2 conflicts with code this generator didn't write:\n"
        "  pyproject.toml: project.name\n"
        '  pyproject.toml: "fastapi" in project.dependencies\n'
        "    AppendToArray 'pyproject.toml': project.dependencies is a string, not an array, so"
        ' "fastapi" can\'t be appended to it\n'
        "Nothing was written."
    )
    by_hand = (
        "Fix the conflicts that have a reason below them by hand and run again; --overwrite"
        " can't replace those."
    )
    assert info.value.hint == by_hand
    run(project, ops.CreateFile("b.txt", "b\n"))
    (project / "b.txt").write_text("mine\n")
    with pytest.raises(HandEditError) as hand:
        run(project, ops.CreateFile("b.txt", "new\n"), depend("fastapi"))
    assert hand.value.hint == by_hand
