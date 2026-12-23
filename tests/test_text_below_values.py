"""Replacing a config value changes only its own lines, not the comments below (ADR-0020)."""

from pathlib import Path

import pytest

from joinwright import Plan, generator, ops
from joinwright.backends._base import default_registry
from joinwright.errors import ConflictError
from joinwright.ops._config import ConfigValue
from joinwright.testing import Project


def _replace(source: str, path: str, key: str, value: ConfigValue) -> str:
    op = ops.SetKey(path, key, value, replace=True)
    backend = default_registry().backend_for(op)
    result = backend.apply(source, op)
    assert backend.apply(result, op) == result
    return result


COMMENT = "\n# my notes about y\n"
YAML_REGION = "\n# BEGIN joinwright:r\nr: 1\n# END joinwright:r\n"
TOML_REGION = "\n# BEGIN joinwright:r\n[r]\nk = 1\n# END joinwright:r\n"


@pytest.mark.parametrize(
    ("path", "old", "new", "before", "after", "below"),
    [
        *(
            (path, old, new, before, after, below)
            for path, old, new, before, after, region, last in (
                (
                    "p.yaml",
                    {"port": 80},
                    {"port": 81},
                    "x: 1\nsvc:\n  port: 80\n",
                    "x: 1\nsvc:\n  port: 81\n",
                    YAML_REGION,
                    "y: 2\n",
                ),
                (
                    "p.yaml",
                    [1, 2],
                    [3],
                    "x: 1\nsvc:\n  - 1\n  - 2\n",
                    "x: 1\nsvc:\n  - 3\n",
                    YAML_REGION,
                    "y: 2\n",
                ),
                (
                    "p.toml",
                    {"port": 80},
                    {"port": 81},
                    "x = 1\n\n[svc]\nport = 80\n",
                    "x = 1\n\nsvc = {port = 81}\n",
                    TOML_REGION,
                    "[y]\na = 2\n",
                ),
            )
            for below in (COMMENT + last, region + last, COMMENT + region + last)
        )
    ],
)
def test_a_value_that_changes_between_runs(
    tmp_path: Path,
    path: str,
    old: ConfigValue,
    new: ConfigValue,
    before: str,
    after: str,
    below: str,
) -> None:
    def version(value: ConfigValue):  # type: ignore[no-untyped-def]
        return generator("svc")(lambda opts, ctx: Plan([ops.SetKey(path, "svc", value)]))

    project = Project(tmp_path, {path: before + below})
    project.run(version(old))  # it's there already
    assert project.read(path) == before + below
    project.assert_idempotent(version(new))
    text = project.read(path)
    assert text is not None
    assert text.endswith(below)
    assert text.replace("\n\n", "\n") == (after + below).replace("\n\n", "\n")


@pytest.mark.parametrize(
    ("source", "key", "value", "expected"),
    [
        (  # a comment as deep as the value, in a nested mapping
            "a:\n  b:\n    c: 1\n    # about c\n\n  # d\n  d: 1\n",
            "a.b",
            {"c": 2},
            "a:\n  b:\n    c: 2\n    # about c\n\n  # d\n  d: 1\n",
        ),
        (  # at the end of the file
            "a:\n  b: 1\n\n# the end\n",
            "a",
            {"b": 2},
            "a:\n  b: 2\n\n# the end\n",
        ),
        (  # items at the key's own indentation
            "a:\n- 1\n- 2\n# c\nc: 1\n",
            "a",
            [3],
            "a:\n- 3\n# c\nc: 1\n",
        ),
        (  # the first comment is part of the text above it
            "a:\n  run: |\n    x\n    # text\n  # below\nb: 1\n",
            "a",
            {"run": "y"},
            "a:\n  run: y\n  # below\nb: 1\n",
        ),
        ("a: |\n  x\n  # text\n# below\nb: 1\n", "a", 5, "a: 5\n# below\nb: 1\n"),
        ("a: |\n  x\n  # text\nb: 1\n", "a", 5, "a: 5\nb: 1\n"),
        ("a: 1\n# below\nb: 1\n", "a", [1], "a:\n  - 1\n# below\nb: 1\n"),
        ("a: {b: 1, c: {d: 1}}\n# below\n", "a.c", 2, "a: {b: 1, c: 2}\n# below\n"),
        (  # a region around all of the value
            "a:\n  # BEGIN joinwright:r\n  b: 1\n  # END joinwright:r\n# below\nc: 1\n",
            "a",
            {"b": 2},
            "a:\n  # BEGIN joinwright:r\n  b: 2\n  # END joinwright:r\n# below\nc: 1\n",
        ),
        (  # one that begins in the value goes with it, with both its markers
            "a:\n  z: 1\n  # BEGIN joinwright:r\n  b: 1\n  # END joinwright:r\n# below\nc: 1\n",
            "a",
            {"b": 2},
            "a:\n  b: 2\n# below\nc: 1\n",
        ),
        ("a:\n  b: 1\n# below\n", "a", {"b": 1}, "a:\n  b: 1\n# below\n"),
        ("# above\nb: 1\n", "a", 1, "# above\nb: 1\na: 1\n"),
        ("b: 1\n# below\n", "a.c", 1, "b: 1\n# below\na:\n  c: 1\n"),
    ],
)
def test_yaml(source: str, key: str, value: ConfigValue, expected: str) -> None:
    assert _replace(source, "p.yaml", key, value) == expected


@pytest.mark.parametrize(
    "source",
    [
        "a: [\n  1,\n  # in it\n]\n# below\nb: 1\n",
        "a: {b: 1,\n\nc: 2}\n# below\nb: 1\n",
    ],
)
def test_yaml_that_cannot_be_kept_is_a_conflict(source: str) -> None:
    """ruamel.yaml writes these on one line."""
    with pytest.raises(ConflictError, match=r"without re-indenting lines it didn't change"):
        _replace(source, "p.yaml", "a", 2)


@pytest.mark.parametrize(
    ("source", "key", "value", "expected"),
    [
        (  # tables in it, and one apart from the others
            "[a]\nx = 1\n[a.b]\ny = 1\n\n# c\n[c]\nz = 1\n\n[a.d]\nw = 1\n# e\n\n[e]\n",
            "a",
            {"x": 2},
            "a = {x = 2}\n\n# c\n[c]\nz = 1\n\n# e\n\n[e]\n",
        ),
        ("[[a]]\nx = 1\n# in it\n[[a]]\nx = 2\n\n# b\n[b]\n", "a", 1, "a = 1\n\n# b\n[b]\n"),
        (  # lines that only look like tables and comments
            '[a]\nx = """\n[no]\n# text\n"""\ny = [\n  1,\n  [2]\n]\n# b\n[b]\n',
            "a",
            1,
            "a = 1\n# b\n[b]\n",
        ),
        (  # beside another table of the same one
            '[tool.x]\na = 1\n\n# note\n\n["tool"."y z"]\nb = 1\n\n# end\n',
            "tool.x",
            {"a": 2},
            '[tool]\nx = {a = 2}\n\n# note\n\n["tool"."y z"]\nb = 1\n\n# end\n',
        ),
        ("a = 1\n# b\nb = 1\n", "a", 2, "a = 2\n# b\nb = 1\n"),
        ("[a]\nx = 1\n[b]\n", "a", 2, "a = 2\n[b]\n"),
    ],
)
def test_toml(source: str, key: str, value: ConfigValue, expected: str) -> None:
    assert _replace(source, "p.toml", key, value) == expected
