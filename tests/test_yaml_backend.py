"""The YAML edit backend (ruamel.yaml, the yaml extra): only the edit's lines change."""

import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

from joinwright import Plan, execute, ops
from joinwright.backends._base import default_registry
from joinwright.backends._config_yaml import YamlBackend, _indentation, _Tagged, _transplant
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

MIXED = """\
site_name: Acme
theme:
    name: material
nav:
- Home: index.md
- Guide:
    - guide/a.md
plugins:
  - search
markdown_extensions:
    - toc:
        permalink: true
"""

TEMPLATE = """\
Resources:
  Bucket:
    Type: AWS::S3::Bucket
    Properties:
      BucketName: !Ref BucketName
      Tags: !If [IsProd, [{Key: env, Value: prod}], !Ref AWS::NoValue]
  Role:
    Properties:
      Arn: !GetAtt [Bucket, Arn]
"""

COMPOSE_ANCHORS = """\
x-base: &base
  image: python:3.13
  environment: [A=1]
services:
  web:
    <<: *base
    ports: ["8000:8000"]
  worker:
    <<: *base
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


def test_a_file_with_no_data_keeps_its_comments() -> None:
    assert _apply("# settings\n", _set("a", 1)) == "# settings\na: 1\n"


def test_each_indentation_the_file_uses_is_tried() -> None:
    result = _apply(MIXED, _append("plugins", "tags"))
    assert result == MIXED.replace("  - search\n", "  - search\n  - tags\n")
    result = _apply(MIXED, _append("markdown_extensions", "admonition"))
    assert result == MIXED + "    - admonition\n"
    result = _apply(MIXED, _append("nav", {"API": "api.md"}))
    assert result == MIXED.replace("guide/a.md\n", "guide/a.md\n- API: api.md\n")


@pytest.mark.parametrize(
    ("source", "op", "expected"),
    [
        (
            "steps:\n  - a\n  - b\n# trailing top comment\nother: 1\n",
            _append("steps", "c"),
            "steps:\n  - a\n  - b\n  - c\n# trailing top comment\nother: 1\n",
        ),
        (
            "job:\n    steps:\n      - a\n    # about env\n    env:\n      A: 1\n",
            _append("job.steps", "b"),
            "job:\n    steps:\n      - a\n      - b\n    # about env\n    env:\n      A: 1\n",
        ),
        (
            "jobs:\n  test:\n    a: 1\n\n  # Deploy\n  deploy:\n    b: 1\n",
            _set("jobs.test.c", 2),
            "jobs:\n  test:\n    a: 1\n    c: 2\n\n  # Deploy\n  deploy:\n    b: 1\n",
        ),
        (  # as indented as the items: about the item before
            "steps:\n  - a\n  # about a\nother: 1\n",
            _append("steps", "c"),
            "steps:\n  - a\n  # about a\n  - c\nother: 1\n",
        ),
        (  # blank lines a block scalar keeps stay in it
            "m:\n  s: |+\n    x\n\nn: 1\n",
            _set("m.t", 2),
            "m:\n  s: |+\n    x\n\n  t: 2\nn: 1\n",
        ),
    ],
)
def test_new_items_go_before_a_comment_heading_the_next_key(
    source: str, op: ops.SetKey | ops.AppendToArray, expected: str
) -> None:
    assert _apply(source, op) == expected


def test_a_line_ruamel_writes_differently_is_kept() -> None:
    assert _apply("a:   1\n", _set("b", 2)) == "a:   1\nb: 2\n"


def test_an_edit_that_would_rewrite_other_lines_is_a_conflict() -> None:
    with pytest.raises(ConflictError) as info:
        backend.apply("a:   1\n", _set("a", 2, replace=True))
    assert str(info.value) == (
        "SetKey 'ci.yml': joinwright can't set a without re-indenting lines it didn't"
        " change (ruamel.yaml writes the lines around it differently, e.g. because the"
        " file indents its lists in more than one way)"
    )
    assert info.value.hint == "Make the change to ci.yml by hand, or indent its lists one way."
    message = r"^AppendToArray 'ci.yml': joinwright can't add 3 to a "
    with pytest.raises(ConflictError, match=message):
        backend.apply("a: [1,   2]\n", _append("a", 3))


def test_custom_tags_are_kept() -> None:
    result = _apply(TEMPLATE, _set("Resources.Bucket.Properties.Versioning.Status", "Enabled"))
    assert result == TEMPLATE.replace(
        "AWS::NoValue]\n", "AWS::NoValue]\n      Versioning:\n        Status: Enabled\n"
    )
    op = _set("Resources.Bucket.Properties.BucketName", "logs", replace=True)
    assert _apply(TEMPLATE, op) == TEMPLATE.replace("!Ref BucketName", "logs")
    op = _set("Resources.Role.Properties.Arn", "arn", replace=True)
    assert _apply(TEMPLATE, op) == TEMPLATE.replace("!GetAtt [Bucket, Arn]", "arn")


def test_data_is_plain() -> None:
    data = backend.data("a: &t true\nb: *t\nc: !Ref x\nd: !Sub {e: 1.5}\n<<: {f: 1}\n")
    assert data == {"a": True, "b": True, "c": _Tagged("!Ref", "x"), "d": {"e": 1.5}, "f": 1}
    assert [type(value) for value in data.values()] == [bool, bool, _Tagged, dict, int]


def test_beside_an_anchor_edits_work() -> None:
    result = _apply(COMPOSE_ANCHORS, _set("services.web.command", "serve"))
    assert result == COMPOSE_ANCHORS.replace(
        '["8000:8000"]\n', '["8000:8000"]\n    command: serve\n'
    )
    op = _set("services.worker.image", "python:3.14", replace=True)  # overrides the merge
    assert _apply(COMPOSE_ANCHORS, op) == COMPOSE_ANCHORS + "    image: python:3.14\n"
    assert _apply("a: &a\n  b: 1\n", _set("a.c", 2)) == "a: &a\n  b: 1\n  c: 2\n"  # unused
    result = _apply("a:\n  <<: {b: [1]}\n", _append("a.b", 2))  # merged from no anchor
    assert result == "a:\n  <<: {b: [1, 2]}\n"


@pytest.mark.parametrize(
    ("op", "message"),
    [
        (
            _set("x-base.restart", "always"),
            "SetKey 'ci.yml': x-base is anchored as &base and used elsewhere, so joinwright"
            " won't change x-base.restart: the change would apply everywhere &base is used",
        ),
        (
            _set("x-base", {}, replace=True),
            "SetKey 'ci.yml': x-base is anchored as &base and used elsewhere, so joinwright"
            " won't change x-base: the change would apply everywhere &base is used",
        ),
        (
            _append("services.web.environment", "B=2"),
            "AppendToArray 'ci.yml': services.web.environment is merged in with << from"
            " &base, so joinwright won't change services.web.environment: the change would"
            " apply everywhere &base is used",
        ),
    ],
)
def test_an_edit_through_an_anchor_is_a_conflict(
    op: ops.SetKey | ops.AppendToArray, message: str
) -> None:
    with pytest.raises(ConflictError) as info:
        backend.apply(COMPOSE_ANCHORS, op)
    assert str(info.value) == message
    assert info.value.hint == "Make the change to ci.yml by hand."


def test_an_edit_through_an_alias_is_a_conflict() -> None:
    source = "a: &a\n  b: 1\nc: *a\nd: &d [1]\ne: *d\n"
    with pytest.raises(ConflictError, match=r"^SetKey 'ci.yml': c is anchored as &a "):
        backend.apply(source, _set("c.x", 1))
    with pytest.raises(ConflictError, match=r"^AppendToArray 'ci.yml': e is anchored as &d "):
        backend.apply(source, _append("e", 2))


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
        ("- a:\n- b\n", (2, 4, 2)),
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
        ("a  \nb\n", "a\nb\n", "c\na\nb\n", "c\na  \nb\n"),  # the start is there
        ("a\nb  \n", "a\nb\n", "a\nb\nc\n", "a\nb  \nc\n"),  # so is the end
        ("a  \nb\n", "a\nb\n", "a\nc\nb\n", "a  \nc\nb\n"),  # one line beside it is
        ("a\nb  \nd\n", "a\nb\nd\n", "a\nb\nc\nd\n", "a\nb  \nc\nd\n"),
        ("a  \nb  \n", "a\nb\n", "a\nc\nb\n", None),  # neither line beside it is
        (
            "a:\n  b\n#\n\nc\n",
            "a:\n  b\n#\n\nc\n",
            "a:\n  b\n#\n\n  x\nc\n",
            "a:\n  b\n  x\n#\n\nc\n",
        ),  # before a comment heading the next key
        ("a\n#\nc\n", "a\n#\nc\n", "a\n#\n\nc\n", "a\n#\n\nc\n"),  # only a blank line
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
