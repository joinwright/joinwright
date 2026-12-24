"""Config ops (SetKey, AppendToArray) and what config backends share."""

import datetime
import json
import math
from collections.abc import MutableMapping
from typing import Any

import pytest

from joinwright import ops
from joinwright.backends._config import Chain, ConfigBackend, plain, same_value, show
from joinwright.errors import ConflictError, PlanError
from joinwright.ops._config import ConfigValue, format_key, package_name


def test_a_dotted_key_is_split_and_a_sequence_kept() -> None:
    op = ops.SetKey("./pyproject.toml", "tool.ruff.line-length", 100)
    assert (op.path, op.key, op.keys) == ("pyproject.toml", ("tool", "ruff", "line-length"), op.key)
    append = ops.AppendToArray("pyproject.toml", ["tool", "setuptools.packages"], "app")
    assert append.keys == ("tool", "setuptools.packages")
    assert not ops.SetKey("a.toml", "a", 1).replace


def test_values_are_normalized() -> None:
    op = ops.SetKey("a.toml", "a", {"b": [1, (2.5, "x")], "c": {"d": True}})
    assert op.value == {"b": (1, (2.5, "x")), "c": {"d": True}}


@pytest.mark.parametrize(
    ("key", "message"),
    [
        ("a..b", r"key 'a\.\.b' has an empty part"),
        ("", r"key '' has an empty part"),
        ((), r"key must be a dotted str or a non-empty sequence of str, not \(\)"),
        (3, r"key must be a dotted str or a non-empty sequence of str, not 3"),
        (("a", ""), r"each key must be a non-empty str, not ''"),
        (("a", 1), r"each key must be a non-empty str, not 1"),
    ],
)
def test_invalid_keys(key: object, message: str) -> None:
    with pytest.raises(PlanError, match=r"^SetKey 'a.toml': " + message):
        ops.SetKey("a.toml", key, 1)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (None, r"value must be a str, number, bool, list or dict, not NoneType None"),
        (math.inf, r"value must be a finite number, not inf"),
        ([1, math.nan], r"value\[1\] must be a finite number, not nan"),
        ({1: "a"}, r"value has a key that isn't a str: 1"),
        ({"a": {"b": object}}, r"value\['a'\]\['b'\] must be a str, number, bool"),
    ],
)
def test_invalid_values(value: object, message: str) -> None:
    with pytest.raises(PlanError, match=r"^AppendToArray 'a.toml': " + message):
        ops.AppendToArray("a.toml", "a", value)  # type: ignore[arg-type]


def test_format_key_quotes_keys_that_need_it() -> None:
    assert format_key(("project", "optional-dependencies", "dev_1")) == (
        "project.optional-dependencies.dev_1"
    )
    assert format_key(("tool", "a.b", 'say "hi"', "é")) == 'tool."a.b"."say \\"hi\\""."é"'


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        (1, 1, True),
        (1, True, False),
        (1, 1.0, False),
        (True, True, True),
        ("a", "a", True),
        ([1, "a"], (1, "a"), True),
        ([1], [1, 2], False),
        ([1], 1, False),
        ({"a": 1, "b": [2]}, {"b": (2,), "a": 1}, True),
        ({"a": 1}, {"a": True}, False),
        ({"a": 1}, {"b": 1}, False),
        ({"a": 1}, [("a", 1)], False),
        (datetime.date(2026, 1, 2), datetime.date(2026, 1, 2), True),
        (datetime.date(2026, 1, 2), "2026-01-02", False),
    ],
)
def test_same_value(a: object, b: object, same: bool) -> None:
    assert same_value(a, b) is same
    assert same_value(b, a) is same


def test_show_and_plain() -> None:
    assert show({"a": ("é", 1.5, None, datetime.date(2026, 1, 2))}) == (
        '{"a": ["é", 1.5, null, "2026-01-02"]}'
    )

    class Wrapped:
        def unwrap(self) -> int:
            return 3

    assert plain(Wrapped()) == 3
    assert plain("x") == "x"


class _PlainJson(ConfigBackend):
    """The shared rules on plain data, with the defaults ConfigBackend has."""

    name = "plain"
    extensions = (".json",)
    table = "object"

    def load(self, source: str, path: str) -> Any:
        return json.loads(source)

    def dump(self, document: Any, source: str) -> str:
        return json.dumps(document)

    def validate(self, source: str, path: str) -> None:
        json.loads(source)

    def data(self, source: str) -> object:
        return json.loads(source)

    def cut(self, source: str, op: ops.SetKey | ops.AppendToArray) -> str:
        return "[]"

    def new_table(self, chain: Chain, key: str, *, last: bool) -> None:
        chain[-1][0][key] = {}

    def new_value(self, value: ConfigValue, parent: object) -> object:
        return json.loads(json.dumps(value))


def test_the_shared_rules_with_the_defaults() -> None:
    backend = _PlainJson()
    op = ops.AppendToArray("a.json", "a.b", "x")
    assert backend.apply("{}", op) == '{"a": {"b": ["x"]}}'
    assert backend.apply('{"a": {"b": [1]}}', op) == '{"a": {"b": [1, "x"]}}'
    message = r"^AppendToArray 'a.json': the file is an array, not an object, so a.b can't be"
    with pytest.raises(ConflictError, match=message + r" appended to$") as info:
        backend.apply("[]", op)
    assert info.value.hint == "Check that a.json is the file the generator means to edit."
    with pytest.raises(ConflictError, match=r"^SetKey 'a.json': a is null, not an object"):
        backend.apply('{"a": null}', ops.SetKey("a.json", "a.b", 1))
    replaced = ops.SetKey("a.json", "a", 2, replace=True)
    assert backend.apply('{"a": "1"}', replaced) == '{"a": 2}'
    root: MutableMapping[str, Any] = {}
    backend.finish(root, [("a",)])
    assert root == {}


# --- AddDependency ----------------------------------------------------------------------


def test_a_dependency_defaults_to_the_projects() -> None:
    op = ops.AddDependency("pyproject.toml", "fastapi>=0.115")
    assert (op.keys, op.value) == (("project", "dependencies"), "fastapi>=0.115")
    dev = ops.AddDependency("pyproject.toml", "pytest", key="dependency-groups.dev")
    assert dev.keys == ("dependency-groups", "dev")


@pytest.mark.parametrize(
    "requirement",
    [
        "",
        ">=1",
        "fast api",
        "-e .",
        "fastapi 1",
        "fastapi-",
        3,
        "idna=3",
        "fastapi>=",
        "fastapi[",
        "fastapi[a",
        "fastapi (>=1",
        "fastapi @",
        "fastapi;",
        "fastapi>=1,",
        "fastapi>=1 2",
        "fastapi\n",
        "fastapi\n>=1",
    ],
)
def test_invalid_requirements(requirement: object) -> None:
    with pytest.raises(PlanError, match=r"^AddDependency 'a.toml': .* isn't a requirement; exp"):
        ops.AddDependency("a.toml", requirement)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "requirement",
    [
        "fastapi",
        "fastapi >= 0.115, < 1",
        "fastapi[standard,all]~=0.115",
        "fastapi[]",
        "fastapi (>=0.115,!=0.116.*)",
        "torch==1!2.0+cu118",
        "fastapi===0.115; python_version < '3.14'",
        "fastapi; python_version < '3.14'",
        "fastapi[all] @ https://example.com/fastapi.whl ; os_name == 'nt'",
    ],
)
def test_valid_requirements(requirement: str) -> None:
    assert ops.AddDependency("a.toml", requirement).value == requirement


@pytest.mark.parametrize(
    ("requirement", "name"),
    [
        ("fastapi", "fastapi"),
        (" FastAPI ~= 0.115", "fastapi"),
        ("fastapi[standard]>=0.115", "fastapi"),
        ("fastapi (>=0.115)", "fastapi"),
        ("fastapi; python_version < '3.14'", "fastapi"),
        ("fastapi @ https://example.com/fastapi.whl", "fastapi"),
        ("fastapi-pagination", "fastapi-pagination"),
        ("Ruamel_.yaml", "ruamel-yaml"),
        ({"include-group": "test"}, None),
    ],
)
def test_package_name(requirement: object, name: str | None) -> None:
    assert package_name(requirement) == name
