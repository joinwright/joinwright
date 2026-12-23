"""Operations that edit config files: TOML, JSON and YAML (ADR-0019).

A config op names a value by its **key path**, the keys from the top of the file down,
e.g. ``("project", "dependencies")``. A string is split on dots, so
``"project.dependencies"`` is the same path; give a sequence when a key contains a dot,
e.g. ``("tool", "setuptools.packages")``.

Values are data, not code: strings, numbers, booleans, lists and dicts with string keys,
nested as deep as needed. The edit backend for the file's type writes them in its syntax
and keeps the rest of the file as it was, comments and key order included.
"""

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from joinwright._paths import validate_path
from joinwright._plan import Operation
from joinwright.errors import PlanError

__all__ = [
    "AddDependency",
    "AppendToArray",
    "ConfigValue",
    "SetKey",
    "format_key",
    "package_name",
]

# A name as in PEP 508, then the end, or the start of extras, a version, a URL or a marker.
_NAME = r"\s*([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)\s*"
_NAMED = re.compile(_NAME + r"(?:$|[\[(<>=!~@;])")
# The shape of a requirement. It catches slips such as "idna=3" and "fastapi>=", but isn't a
# full check: a version, URL or marker can still be wrong.
_VERSION = r"(?:===|[=~!<>]=|[<>])\s*[A-Za-z0-9._*+!-]+\s*"
_VERSIONS = rf"{_VERSION}(?:,\s*{_VERSION})*"
_REQUIREMENT = re.compile(
    _NAME
    + r"(?:\[[A-Za-z0-9._,\s-]*\]\s*)?"
    + rf"(?:@\s*[^\s;].*|(?:{_VERSIONS}|\(\s*{_VERSIONS}\)\s*)?(?:;\s*\S.*)?)"
)

type ConfigValue = str | int | float | bool | Sequence["ConfigValue"] | Mapping[str, "ConfigValue"]
"""A value a config op writes. Lists are stored as tuples."""


@dataclass(frozen=True)
class SetKey(Operation):
    """Set a key in a config file, unless it already has that value.

    ::

        ops.SetKey("pyproject.toml", "tool.ruff.line-length", 100)
        ops.SetKey("package.json", "scripts.test", "vitest run")
        ops.SetKey("pyproject.toml", ("tool", "uv", "sources", "app"), {"workspace": True})

    Tables (objects, mappings) on the way to the key are created if they're missing. If
    one of them is some other kind of value, or the key already has a different value,
    it's a :class:`~joinwright.errors.ConflictError`, unless ``replace`` is true; then
    the key gets the new value. A table on the way is never replaced.

    Args:
        path: The file, relative to the project root.
        key: The key path, as a dotted string or a sequence of keys. Stored as a tuple.
        value: The value. A dict is written as one value: an inline table in TOML.
        replace: If the key has a different value, replace it. The engine uses this to
            update a value it set (ADR-0017).
    """

    path: str
    key: str | Sequence[str]
    value: ConfigValue
    replace: bool = field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", validate_path(self.path))
        object.__setattr__(self, "key", _key_path("SetKey", self.path, self.key))
        object.__setattr__(self, "value", _config_value("SetKey", self.path, self.value))

    @property
    def keys(self) -> tuple[str, ...]:
        """The key path as a tuple (what ``key`` is stored as)."""
        return tuple(self.key)


@dataclass(frozen=True)
class AppendToArray(Operation):
    """Append a value to an array (list, sequence) in a config file, unless it's there.

    ::

        ops.AppendToArray("pyproject.toml", "tool.ruff.lint.select", "I")
        ops.AppendToArray("package.json", "workspaces", "packages/api")

    The value is already there if an element is equal to it, as data: ``1`` isn't the
    same as ``true`` or ``1.0``, and ``"fastapi"`` isn't the same as ``"fastapi>=0.115"``.
    A missing array is created, with the tables on the way to it. If the key, or a table
    on the way, is some other kind of value, it's a
    :class:`~joinwright.errors.ConflictError`. The array's layout is kept: one line, or
    one element per line.

    To add a Python package to a list of requirements, use :class:`AddDependency`, which
    compares package names.

    Args:
        path: The file, relative to the project root.
        key: The key path of the array, as a dotted string or a sequence of keys. Stored
            as a tuple.
        value: The value to append.
    """

    path: str
    key: str | Sequence[str]
    value: ConfigValue

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", validate_path(self.path))
        object.__setattr__(self, "key", _key_path("AppendToArray", self.path, self.key))
        object.__setattr__(self, "value", _config_value("AppendToArray", self.path, self.value))

    @property
    def keys(self) -> tuple[str, ...]:
        """The key path as a tuple (what ``key`` is stored as)."""
        return tuple(self.key)


@dataclass(frozen=True)
class AddDependency(Operation):
    """Add a Python package to a list of requirements, unless the package is already there.

    ::

        ops.AddDependency("pyproject.toml", "fastapi>=0.115")
        ops.AddDependency("pyproject.toml", "pytest>=8", key="dependency-groups.dev")

    The package is already there if the list has any requirement for it: ``"FastAPI"`` and
    ``"fastapi[standard]>=0.100; python_version < '3.14'"`` both count as ``fastapi``. That
    requirement is left as it is, even if its version or extras differ, so the project
    decides which version it uses. Otherwise this works like :class:`AppendToArray`,
    which compares whole values.

    A list under ``project`` isn't added to if the file has no ``[project]`` table, or if
    its ``dynamic`` says the list comes from somewhere else: the result wouldn't be a valid
    ``pyproject.toml``. The run warns, every time, and does the rest of the plan.

    Only TOML files are supported.

    Args:
        path: The file, relative to the project root.
        requirement: The requirement to add, e.g. ``"fastapi>=0.115"`` (PEP 508).
        key: The key path of the list, as a dotted string or a sequence of keys. Stored
            as a tuple.
    """

    path: str
    requirement: str
    key: str | Sequence[str] = field(default="project.dependencies", kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", validate_path(self.path))
        object.__setattr__(self, "key", _key_path("AddDependency", self.path, self.key))
        if not _is_requirement(self.requirement):
            raise PlanError(
                f"AddDependency {self.path!r}: {self.requirement!r} isn't a requirement;"
                " expected e.g. 'fastapi' or 'fastapi>=0.115'"
            )

    @property
    def keys(self) -> tuple[str, ...]:
        """The key path as a tuple (what ``key`` is stored as)."""
        return tuple(self.key)

    @property
    def value(self) -> str:
        """The requirement: the value that goes into the list."""
        return self.requirement


def _is_requirement(text: object) -> bool:
    return (
        isinstance(text, str)
        and text.splitlines() == [text]  # one line, without a line break at the end
        and _REQUIREMENT.fullmatch(text) is not None
    )


def package_name(requirement: object) -> str | None:
    """The normalized name of the package ``requirement`` is for, or ``None`` if it isn't one.

    Names are the same if they differ only in case and in ``-``, ``_`` and ``.`` (PEP 503).
    """
    match = _NAMED.match(requirement) if isinstance(requirement, str) else None
    return re.sub(r"[-_.]+", "-", match[1]).lower() if match else None


def format_key(keys: Sequence[str]) -> str:
    """A key path for messages: ``project.dependencies``, quoting keys that need it."""
    return ".".join(key if _bare(key) else '"' + key.replace('"', '\\"') + '"' for key in keys)


def _bare(key: str) -> bool:
    return bool(key) and all(char.isalnum() or char in "-_" for char in key) and key.isascii()


def _key_path(op: str, path: str, key: object) -> tuple[str, ...]:
    if isinstance(key, str):
        parts = tuple(key.split("."))
        if not all(parts):
            raise PlanError(
                f"{op} {path!r}: key {key!r} has an empty part; write keys like"
                " 'project.dependencies', or give a sequence of keys"
            )
        return parts
    if not isinstance(key, Sequence) or not key:
        raise PlanError(
            f"{op} {path!r}: key must be a dotted str or a non-empty sequence of str, not {key!r}"
        )
    for part in key:
        if not isinstance(part, str) or not part:
            raise PlanError(f"{op} {path!r}: each key must be a non-empty str, not {part!r}")
    return tuple(key)


def _config_value(op: str, path: str, value: object, where: str = "value") -> ConfigValue:
    if isinstance(value, str | bool | int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PlanError(f"{op} {path!r}: {where} must be a finite number, not {value!r}")
        return value
    if isinstance(value, list | tuple):
        return tuple(
            _config_value(op, path, item, f"{where}[{index}]") for index, item in enumerate(value)
        )
    if isinstance(value, Mapping):
        items = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise PlanError(f"{op} {path!r}: {where} has a key that isn't a str: {key!r}")
            items[key] = _config_value(op, path, item, f"{where}[{key!r}]")
        return items
    raise PlanError(
        f"{op} {path!r}: {where} must be a str, number, bool, list or dict, not"
        f" {type(value).__name__} {value!r}"
    )
