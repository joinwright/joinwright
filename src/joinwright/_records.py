"""Edits as manifest records, and records back as edits (ADR-0016).

Built-in ops and anchors are recorded by their class name; ops and anchors from installed
packages as ``"package.module:ClassName"``, and they must be dataclasses with simple
fields. Turning a record back into an op never imports a module: a package's class is
looked up only among modules already imported (by loading the installed edit backends).
"""

import dataclasses
import json
import math
import sys
import textwrap
from typing import Any

from joinwright import anchors
from joinwright._manifest import EditRecord, RunKey, Table, Value
from joinwright._plan import Operation
from joinwright.anchors import Anchor
from joinwright.backends._base import EditBackend
from joinwright.errors import PlanError
from joinwright.ops._code import AppendToList, InsertInto
from joinwright.ops._config import AddDependency, AppendToArray, SetKey, format_key, package_name
from joinwright.ops._imports import AddImport
from joinwright.ops._region import ReplaceRegion

__all__ = ["describe_edit", "in_its_language", "is_from_package", "op_of", "record_of"]

_BUILTIN_MODULES = (
    "joinwright.anchors",
    "joinwright.ops._code",
    "joinwright.ops._config",
    "joinwright.ops._imports",
    "joinwright.ops._region",
)


def record_of(op: Operation, run: RunKey) -> EditRecord:
    """Return the record of ``op``, made by ``run``.

    Raises:
        PlanError: if ``op`` or its anchor can't be recorded.
    """
    match op:
        case AddImport():
            return EditRecord(op.path, "AddImport", run, code=str(op))
        case InsertInto():
            code = textwrap.dedent(op.code).strip("\n")
            return EditRecord(
                op.path,
                "InsertInto",
                run,
                code=code,
                anchor=_anchor(op.anchor, op),
                position=op.position,
            )
        case AppendToList():
            return EditRecord(
                op.path, "AppendToList", run, code=op.value, anchor=_anchor(op.anchor, op)
            )
        case SetKey() | AppendToArray() | AddDependency():
            # Sorted, so a dict with its keys in another order is the same edit.
            value = json.dumps(op.value, ensure_ascii=False, sort_keys=True)
            return EditRecord(op.path, type(op).__name__, run, code=value, key=op.keys)
        case ReplaceRegion():
            # The region is its anchor; where a new one goes isn't part of the edit.
            region: dict[str, Value] = {"kind": "Region", "id": op.region_id}
            if op.comment is not None:
                region["comment"] = op.comment
            return EditRecord(
                op.path, "ReplaceRegion", run, code=op.content, anchor=Table.of(region)
            )
    if not dataclasses.is_dataclass(op):
        raise PlanError(
            f"{type(op).__name__} {op.path!r} can't be recorded in the manifest: operations"
            " from packages must be dataclasses"
        )
    values = {
        field.name: _value(getattr(op, field.name), op, field.name)
        for field in dataclasses.fields(op)
        if field.name != "path" and getattr(op, field.name) is not None
    }
    return EditRecord(op.path, _kind(op), run, fields=Table.of(values))


def is_from_package(op: Operation) -> bool:
    """Whether ``op`` isn't one of joinwright's own."""
    return ":" in _kind(op)


def _kind(obj: object) -> str:
    cls = type(obj)
    if cls.__module__ in _BUILTIN_MODULES:
        return cls.__name__
    return f"{cls.__module__}:{cls.__qualname__}"


def _anchor(anchor: Anchor, op: Operation) -> Table:
    if not dataclasses.is_dataclass(anchor):
        raise PlanError(
            f"{type(op).__name__} {op.path!r}: the anchor {anchor!r} can't be recorded in the"
            " manifest: anchors from packages must be dataclasses"
        )
    values: dict[str, Value] = {"kind": _kind(anchor)}
    for field in dataclasses.fields(anchor):
        value = getattr(anchor, field.name)
        if value is not None:
            values[field.name] = _value(value, op, field.name)
    return Table.of(values)


def _value(value: object, op: Operation, name: str) -> Value:
    if isinstance(value, Anchor):
        return _anchor(value, op)
    if isinstance(value, float) and math.isnan(value):
        pass  # NaN never equals itself, so it can't identify an edit
    elif isinstance(value, str | int | float | bool):
        return value
    elif isinstance(value, tuple | list) and all(isinstance(item, str) for item in value):
        return tuple(value)
    raise PlanError(
        f"{type(op).__name__} {op.path!r}: field {name!r} can't be recorded in the manifest:"
        f" {type(value).__name__} {value!r} isn't a string, number, boolean, list of strings"
        " or anchor"
    )


def op_of(record: EditRecord) -> Operation | None:
    """Return the op ``record`` was made from, or ``None`` if its kind is unknown here."""
    try:
        match record.op:
            case "AddImport":
                return _add_import(record)
            case "SetKey" | "AppendToArray" | "AddDependency":
                if record.key is None or record.code is None:
                    return None
                value = json.loads(record.code)
                if record.op == "AddDependency":
                    return AddDependency(record.path, value, key=record.key)
                config_op = SetKey if record.op == "SetKey" else AppendToArray
                return config_op(record.path, record.key, value)
            case "ReplaceRegion":
                return _region(record)
            case "InsertInto" | "AppendToList":
                anchor = _anchor_of(record.anchor)
                if anchor is None or record.code is None:
                    return None
                if record.op == "AppendToList":
                    return AppendToList(record.path, anchor, record.code)  # type: ignore[arg-type]
                position: Any = record.position or "end"
                return InsertInto(record.path, anchor, record.code, position=position)
        cls = _class(record.op)
        if cls is None or record.fields is None:
            return None
        values = {key: _python(value) for key, value in record.fields.items}
        op = cls(path=record.path, **values)
        return op if isinstance(op, Operation) else None
    except (PlanError, TypeError, ValueError):
        return None


def _region(record: EditRecord) -> ReplaceRegion | None:
    table = record.anchor
    if not isinstance(table, Table) or table.get("kind") != "Region" or record.code is None:
        return None
    region_id, comment = table.get("id"), table.get("comment")
    if not isinstance(region_id, str):
        return None
    return ReplaceRegion(record.path, region_id, record.code, comment=comment)  # type: ignore[arg-type]


def _add_import(record: EditRecord) -> AddImport | None:
    code = record.code or ""
    if code.startswith("from ") and " import " in code:
        module, names = code.removeprefix("from ").split(" import ", 1)
        return AddImport(record.path, module, names.split(", "))
    if code.startswith("import "):
        return AddImport(record.path, code.removeprefix("import "))
    return None


def _anchor_of(table: Value | None) -> Anchor | None:
    if not isinstance(table, Table):
        return None
    kind = table.get("kind")
    cls = getattr(anchors, kind, None) if isinstance(kind, str) and ":" not in kind else None
    if cls is None and isinstance(kind, str):
        cls = _class(kind)
    if not (isinstance(cls, type) and issubclass(cls, Anchor)) or cls is Anchor:
        return None
    values = {key: _python(value) for key, value in table.items if key != "kind"}
    return cls(**values)


def _python(value: Value) -> object:
    if isinstance(value, Table):
        anchor = _anchor_of(value)
        if anchor is None:
            raise ValueError(f"not an anchor this joinwright knows: {value.toml()}")
        return anchor
    return value


def _class(kind: str) -> type | None:
    """The class ``"module:Name"`` names, if its module is already imported."""
    module_name, _, name = kind.partition(":")
    module = sys.modules.get(module_name)
    cls = getattr(module, name, None) if module is not None and name else None
    return cls if isinstance(cls, type) else None


def in_its_language(op: Operation, backend: EditBackend) -> str | None:
    """What ``op`` is, in the words of ``backend``: its identity (``function 'health'``), or
    else its description; ``None`` if the backend gives neither.

    Raises:
        JoinwrightError: if ``op`` isn't valid in the file's language.
    """
    for method in ("identity", "describe"):  # both optional; see EditBackend
        function = getattr(backend, method, None)
        what = function(op) if callable(function) else None
        if what is not None:
            return str(what)
    return None


def describe_edit(record: EditRecord) -> str:
    """What the edit is, for messages and ``status``: its code, or the value and list."""
    if record.op == "AppendToList" and record.anchor is not None:
        return f"{record.code} in {record.anchor.get('name')}"
    if record.op == "ReplaceRegion" and record.anchor is not None:
        return f"region {record.anchor.get('id')!r}"
    if record.key is not None and record.op in ("SetKey", "AppendToArray", "AddDependency"):
        key = format_key(record.key)
        if record.op == "AddDependency" and (op := op_of(record)) is not None:
            # By package: the project's requirement for it may be another one.
            assert isinstance(op, AddDependency)
            return f"{package_name(op.requirement)} in {key}"
        return f"{key} = {record.code}" if record.op == "SetKey" else f"{record.code} in {key}"
    if record.code is not None:
        return record.code.splitlines()[0] if record.code else ""
    return f"{record.op.rpartition(':')[2]} {record.fields.toml() if record.fields else ''}"
