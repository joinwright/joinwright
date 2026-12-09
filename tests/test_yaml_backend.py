"""The YAML edit backend (ruamel.yaml, the yaml extra): only the edit's lines change."""

import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

from joinwright import Plan, execute, ops
from joinwright.backends.base import default_registry
from joinwright.backends.config_yaml import YamlBackend, _indentation, _transplant
from joinwright.errors import BackendError, ConflictError, ParseError

backend = YamlBackend()

WORKFLOW = """\
name: CI

on:
  push:
    branches: [main]
  pull_request:

jobs:
  test:
    runs-on: ubuntu-latest   # the runner
    strategy:
      matrix:
        python: ["3.13", "3.14"]
    steps:
      - uses: actions/checkout@v4
      - run: |
          uv sync --locked
          uv run pytest
"""

COMPOSE = """\
services:
    web:
        image: "nginx:latest"
        ports:
            - "8080:80"
    db:
        image: postgres:16
"""

MKDOCS = """\
site_name: Acme
nav:
- Home: index.md
markdown_extensions:
  - toc:
      permalink: true
"""


def _apply(source: str, op: ops.SetKey | ops.AppendToArray) -> str:
    """Apply ``op``, check the result parses, and that applying it again changes nothing."""
    result = backend.apply(textwrap.dedent(source), op)
    backend.validate(result, op.path)
    assert backend.apply(result, op) == result, f"{type(op).__name__} isn't idempotent"
    return result


def _set(key: Any, value: Any, **kwargs: Any) -> ops.SetKey:
    return ops.SetKey("ci.yml", key, value, **kwargs)


def _append(key: Any, value: Any) -> ops.AppendToArray:
    return ops.AppendToArray("ci.yml", key, value)


def test_it_is_a_built_in_backend_for_yaml_files() -> None:
    registry = default_registry()
    assert registry.backend_for(ops.SetKey("a.yaml", "a", 1)).name == "yaml"
    assert registry.backend_for(_set("a", 1)).name == "yaml"


def test_validate_reports_the_line_and_column() -> None:
    with pytest.raises(ParseError) as info:
        backend.validate("a: 1\nb: [1\n", "ci.yml")
    assert str(info.value).startswith("'ci.yml' isn't valid YAML: line 3, column 1: ")
    assert info.value.hint == "Fix the syntax error in ci.yml and run again."
    with pytest.raises(ParseError, match=r"^'ci.yml' isn't valid YAML: .*"):
        backend.validate("a: b: c\n", "ci.yml")


def test_a_nested_key_in_a_workflow() -> None:
    result = _apply(WORKFLOW, _set("jobs.test.timeout-minutes", 10))
    assert result == WORKFLOW + "    timeout-minutes: 10\n"


def test_a_flow_sequence_stays_on_one_line() -> None:
    result = _apply(WORKFLOW, _append("jobs.test.strategy.matrix.python", "3.15"))
    assert result == WORKFLOW.replace('["3.13", "3.14"]', '["3.13", "3.14", "3.15"]')
    result = _apply(WORKFLOW, _append("on.push.branches", "release"))
    assert result == WORKFLOW.replace("[main]", "[main, release]")


def test_new_mappings_and_sequences_follow_the_file() -> None:
    result = _apply(WORKFLOW, _set("env", {"A": "x", "B": ["y"]}))
    assert result == WORKFLOW + "env:\n  A: x\n  B:\n    - y\n"
    result = _apply(COMPOSE, _set("services.cache.image", "redis:7"))
    assert result == COMPOSE + "    cache:\n        image: redis:7\n"


def test_values_keep_their_quotes() -> None:
    result = _apply(COMPOSE, _set("services.web.image", "nginx:1.27", replace=True))
    assert result == COMPOSE.replace('"nginx:latest"', '"nginx:1.27"')
    result = _apply(COMPOSE, _append("services.web.ports", "443:443"))
    assert result == COMPOSE.replace('"8080:80"\n', '"8080:80"\n            - "443:443"\n')
    assert _apply("a: ['x', \"y\"]\n", _append("a", "z")) == "a: ['x', \"y\", z]\n"
    assert _apply("a: ['x']\n", _append("a", 1)) == "a: ['x', 1]\n"
    assert _apply("a: ['x']\n", _append("a", "b\nc")) == "a: ['x', \"b\\nc\"]\n"


def test_a_file_that_indents_sequences_two_ways() -> None:
    result = _apply(MKDOCS, _append("markdown_extensions", "admonition"))
    assert result == MKDOCS + "  - admonition\n"
    result = _apply(MKDOCS, _append("nav", {"API": "api.md"}))
    assert result == MKDOCS.replace("index.md\n", "index.md\n- API: api.md\n")


def test_inside_flow_style_new_values_are_flow_style() -> None:
    assert _apply("a: {b: 1}\n", _set("a.c.d", [1])) == "a: {b: 1, c: {d: [1]}}\n"


def test_an_empty_file() -> None:
    assert _apply("", _set("a.b", [1])) == "a:\n  b:\n    - 1\n"


def test_a_layout_ruamel_doesnt_keep_is_written_as_ruamel_writes_it() -> None:
    assert _apply("a:   1\n", _set("b", 2)) == "a: 1\nb: 2\n"


def test_several_documents_are_a_conflict() -> None:
    with pytest.raises(ConflictError) as info:
        backend.apply("a: 1\n---\nb: 2\n", _set("c", 3))
    assert str(info.value) == (
        "SetKey 'ci.yml': the file has 2 YAML documents, and joinwright only edits files"
        " with one, so c can't be changed"
    )
    assert info.value.hint == "Make the change to ci.yml by hand."


def test_the_top_level_must_be_a_mapping() -> None:
    message = r"the file is a sequence, not a mapping, so a can't be appended to$"
    with pytest.raises(ConflictError, match=message):
        backend.apply("- 1\n", _append("a", 1))
    with pytest.raises(ConflictError, match=r"a is a string, not a mapping"):
        backend.apply("a: x\n", _set("a.b", 1))


def test_an_explicit_start_is_kept() -> None:
    assert _apply("---\na: 1\n", _set("b", 2)) == "---\na: 1\nb: 2\n"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("", (2, 4, 2)),
        ("a:\n    b: 1\n", (4, 6, 4)),
        ("a:\n  - 1\n", (2, 4, 2)),
        ("a:\n- 1\nb:\n   c: 1\n", (3, 2, 0)),
        ("- a:\n    b: 1\n", (2, 4, 2)),
        ("# a:\n\ta:\n  b: 1\n", (2, 4, 2)),
        ("a: 1\nb: 2\n", (2, 4, 2)),
    ],
)
def test_indentation(source: str, expected: tuple[int, int, int]) -> None:
    assert _indentation(source) == expected


@pytest.mark.parametrize(
    ("source", "baseline", "edited", "expected"),
    [
        ("a:  1\nb: 2\n", "a: 1\nb: 2\n", "a: 1\nb: 3\n", "a:  1\nb: 3\n"),
        ("a:  1\nb: 2\n", "a: 1\nb: 2\n", "a: 2\nb: 2\n", None),  # a changed line isn't there
        ("x\na\nb\n", "a\nb\n", "a\nc\nb\n", "x\na\nc\nb\n"),
        ("a\nx\nb\n", "a\nb\n", "a\nc\nb\n", None),  # the lines around it aren't together
        ("a\nx\nb\nc\n", "a\nb\nc\n", "c\n", None),  # the lines to delete aren't in a row
        ("a\nb\n", "a\nb\n", "c\na\nb\n", "c\na\nb\n"),
        ("a  \nb\n", "a\nb\n", "c\na\nb\n", None),
        ("a\nb  \n", "a\nb\n", "a\nb\nc\n", None),
    ],
)
def test_transplant(source: str, baseline: str, edited: str, expected: str | None) -> None:
    assert _transplant(source, baseline, edited) == expected


def test_without_the_yaml_extra_editing_yaml_is_a_clear_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "ruamel.yaml", None)
    (tmp_path / "ci.yml").write_text(WORKFLOW)
    (tmp_path / "pyproject.toml").write_text("[project]\n")
    plan = Plan([ops.SetKey("pyproject.toml", "project.name", "a"), _set("env.A", "x")])
    with pytest.raises(BackendError) as info:
        execute(plan, tmp_path, dry_run=False)
    assert str(info.value) == "Editing ci.yml needs ruamel.yaml, which isn't installed."
    assert info.value.hint == (
        "Install the yaml extra: pip install 'joinwright[yaml]' (or uv add 'joinwright[yaml]')."
    )
    assert (tmp_path / "pyproject.toml").read_text() == "[project]\n"
