"""Which parts of recorded edits are about the same thing (ADR-0032, ADR-0033).

Records can overlap: one run imports ``x`` and ``y`` from a module and another only ``x``, or one
sets ``tool.x`` and another ``tool.x.a``. So they're compared part by part. The parts of an
import are its names, and those of a mapping are its keys.
"""

import json
import posixpath
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

from joinwright._edits import identity_of
from joinwright._manifest import EditRecord, Table
from joinwright._records import op_of, record_of
from joinwright.backends._base import BackendRegistry
from joinwright.backends._config import same_value
from joinwright.errors import JoinwrightError
from joinwright.ops._config import SetKey, package_name
from joinwright.ops._imports import AddImport

__all__ = [
    "MARKERS",
    "Overlaps",
    "bound_by",
    "is_dependency",
    "joined",
    "parts_of",
    "same_package",
    "without_names",
]

MARKERS = "markers"
"""In ``adopted``: the user placed the markers of the region."""

_CONFIG = ("SetKey", "AppendToArray", "AddDependency")


def parts_of(record: EditRecord) -> dict[str, EditRecord]:
    """The parts of ``record`` as records without marks: the names of an import, or the keys
    of a mapping. Empty for anything else, which has none."""
    op, plain = op_of(record), _plain(record)
    if isinstance(op, AddImport):
        return {
            name: replace(plain, code=str(AddImport(op.path, op.module, [name])))
            for name in op.names
        }
    if isinstance(op, SetKey) and isinstance(value := json.loads(record.code or ""), dict):
        return {
            key: record_of(SetKey(op.path, (*op.keys, key), item), record.run)
            for key, item in value.items()
        }
    return {}


def joined(records: Iterable[EditRecord]) -> list[EditRecord]:
    """``records``, parts of one record, with the names of an import put together again."""
    names: list[str] = []
    rest: list[EditRecord] = []
    module = ""
    for record in records:
        op = op_of(record)
        if isinstance(op, AddImport) and op.names:
            names += op.names
            module = op.module
            first = record
        else:
            rest.append(record)
    if names:
        rest.append(replace(first, code=str(AddImport(first.path, module, names))))
    return rest


def bound_by(record: EditRecord) -> dict[str, EditRecord]:
    """What an import binds: each name in the file, with the part of ``record`` that imports it."""
    op = op_of(record)
    if not isinstance(op, AddImport):
        return {}
    if not op.names:
        return {op.module_alias or op.module_name.partition(".")[0]: _plain(record)}
    pieces = parts_of(record).values()
    return {
        alias or name.removeprefix("type "): piece
        for (name, alias), piece in zip(op.aliased_names, pieces, strict=True)
    }


def without_names(record: EditRecord, gone: EditRecord) -> EditRecord | None:
    """``record``, an import, without the names of ``gone``; ``None`` if it has no others."""
    op, other = op_of(record), op_of(gone)
    assert isinstance(op, AddImport) and isinstance(other, AddImport)
    names = [name for name in op.names if name not in other.names]
    if not names:
        return None
    adopted = record.adopted
    if isinstance(adopted, tuple):
        kept = tuple(name for name in adopted if name in names)
        adopted = len(kept) == len(names) or kept or False
    return replace(record, code=str(AddImport(op.path, op.module, names)), adopted=adopted)


def is_dependency(record: EditRecord) -> bool:
    """Whether the edit adds a Python requirement, which the project's own code may use too."""
    if record.op == "AddDependency":
        return True
    key = record.key or ()
    if (
        record.op != "AppendToArray"
        or posixpath.basename(record.path) != "pyproject.toml"
        or not (
            key in (("project", "dependencies"), ("build-system", "requires"))
            or (len(key) == 3 and key[:2] == ("project", "optional-dependencies"))
            or (len(key) == 2 and key[0] == "dependency-groups")
        )
    ):
        return False
    # Not e.g. { include-group = "test" }.
    return package_name(json.loads(record.code or "")) is not None


@dataclass(frozen=True)
class Overlaps:
    """Compares records.

    Args:
        registry: Returns the edit backends, which know when two pieces of code are the same.
    """

    registry: Callable[[], BackendRegistry]

    def covers(self, record: EditRecord, part: EditRecord) -> bool:
        """Whether ``record`` is about all of ``part``, a part of a record or a whole one.

        A value counts by its place, whatever it is; an element of an array by its value.
        """
        if record.path != part.path:
            return False
        if record.key is not None and part.key is not None:
            return _covers_key(record, part)
        if record.op != part.op:
            return False
        if record.op == "AddImport":
            return _import_names(part) <= _import_names(record)
        if record.op == "ReplaceRegion":
            return _region_id(record) == _region_id(part)
        if record.op != "InsertInto":  # AppendToList, or an op from a package
            return _plain(replace(record, run=part.run)) == _plain(part)
        if _container(record) != _container(part):
            return False
        if record.code == part.code:
            return True
        name = identity_of(self.registry(), record)
        if name is not None:
            return name == identity_of(self.registry(), part)
        return self._equivalent(record, part)

    def _equivalent(self, a: EditRecord, b: EditRecord) -> bool:
        op = op_of(a)
        if op is None:
            return False
        try:
            equivalent = getattr(self.registry().backend_for(op), "equivalent", None)
        except JoinwrightError:
            return False
        return callable(equivalent) and bool(equivalent(a.code or "", b.code or ""))

    def marks(self, record: EditRecord, part: EditRecord) -> bool:
        """Whether ``part``, which ``record`` covers, was there before joinwright."""
        adopted = record.adopted
        if isinstance(adopted, bool):
            return adopted
        if record.op == "AddImport":
            return any(
                self.covers(piece, part)
                for name, piece in parts_of(record).items()
                if name in adopted
            )
        below = (part.key or ())[len(record.key or ()) :]
        return not below or below[0] in adopted

    def left_of(self, record: EditRecord, live: Iterable[EditRecord]) -> list[EditRecord]:
        """What's left of ``record``, which is no longer generated, for a user to be told of.

        That's without what one of the ``live`` records covers, and what was there before
        joinwright, unless joinwright's version replaced it. ``[record]`` if that's all of it,
        and otherwise its parts.
        """
        needed = [other for other in live if other.path == record.path]
        if record.adopted is True:
            if not record.replaced:
                return []
        elif isinstance(record.adopted, tuple) and record.adopted != (MARKERS,):
            left = []
            for name, part in parts_of(record).items():
                if name not in record.adopted:
                    left += self.left_of(part, needed)
                elif record.replaced:
                    left += self.left_of(replace(part, adopted=True, replaced=True), needed)
            return left
        if any(self.covers(other, record) for other in needed):
            return []
        parts = parts_of(record)
        if not any(_overlaps(other, record) or self._shares(other, parts) for other in needed):
            return [record]
        left = [
            piece
            for part in parts.values()
            for piece in self.left_of(
                replace(part, adopted=record.adopted, replaced=record.replaced), needed
            )
        ]
        return left if parts else [record]

    def _shares(self, record: EditRecord, parts: dict[str, EditRecord]) -> bool:
        return record.op == "AddImport" and any(self.covers(record, p) for p in parts.values())


def _plain(record: EditRecord) -> EditRecord:
    return replace(record, removed=False, stale=False, adopted=False, replaced=False)


def _overlaps(record: EditRecord, table: EditRecord) -> bool:
    """Whether ``record`` is about something in the value that ``table`` sets, or around it."""
    if record.key is None or table.key is None:
        return False
    size = min(len(record.key), len(table.key))
    return record.key[:size] == table.key[:size]


def _covers_key(record: EditRecord, part: EditRecord) -> bool:
    assert record.key is not None and part.key is not None
    if record.op != "SetKey":
        if record.key != part.key or part.op == "SetKey":
            return False
        if record.op == part.op == "AppendToArray":
            return same_value(json.loads(record.code or ""), json.loads(part.code or ""))
        return _package(record) == _package(part) is not None
    if part.key[: len(record.key)] != record.key:
        return False
    value = json.loads(record.code or "")
    for key in part.key[len(record.key) :]:
        if not isinstance(value, dict) or key not in value:
            return False
        value = value[key]
    wanted = json.loads(part.code or "")
    if part.op != "SetKey":
        return isinstance(value, list) and any(same_value(item, wanted) for item in value)
    # A mapping with more keys is compared key by key.
    return not (isinstance(value, dict) and isinstance(wanted, dict) and wanted.keys() - value)


def same_package(one: EditRecord, other: EditRecord) -> bool:
    """Whether both are requirements for one package, in lists of dependencies."""
    return is_dependency(one) and is_dependency(other) and _package(one) == _package(other)


def _package(record: EditRecord) -> str | None:
    return package_name(json.loads(record.code or ""))


def _import_names(record: EditRecord) -> set[tuple[str, str, str]]:
    """What an import binds, and an ordinary one a type as well."""
    op = op_of(record)
    if not isinstance(op, AddImport) or not op.names:
        return {(record.code or "", "", "")}
    names = set()
    for name, alias in op.aliased_names:
        exported = name.removeprefix("type ")
        names.add((op.module, name, alias or exported))
        names.add((op.module, f"type {exported}", alias or exported))
    return names


def _region_id(record: EditRecord) -> object:
    return record.anchor.get("id") if record.anchor is not None else None


def _container(record: EditRecord) -> object:
    """The body an ``InsertInto`` puts its code in."""
    anchor = record.anchor
    if anchor is None or record.position not in ("before", "after"):
        return anchor
    return anchor.get("within") or Table.of({"kind": "Module"})
