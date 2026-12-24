"""The manifest: what joinwright generated in a project (ADR-0016).

``.joinwright/manifest.toml`` records every file joinwright wrote, with a hash of the text
it wrote and the runs (generator and options) that wrote it, so a re-run can update its
own output and stop before overwriting a hand edit (ADR-0017). The file is written by
:func:`dumps` and read with the standard library's ``tomllib`` by :func:`loads`; both are
deterministic, so re-running a generator leaves the file unchanged.
"""

import hashlib
import math
import re
import shlex
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import PurePath
from typing import Any

from joinwright._options import option_specs
from joinwright.errors import ManifestError, PlanError

__all__ = [
    "MANIFEST_PATH",
    "VERSION",
    "EditRecord",
    "FileRecord",
    "Manifest",
    "OptionValue",
    "RunKey",
    "Table",
    "dumps",
    "hash_text",
    "loads",
    "sorted_runs",
]

MANIFEST_PATH = ".joinwright/manifest.toml"
"""Where the manifest is, relative to the project root."""

VERSION = 2
"""The newest manifest format version this joinwright reads. It writes the oldest that has what's
needed: 2 only if an entry says what was there before joinwright (ADR-0033)."""

OptionValue = str | int | float | bool | tuple[str, ...]
"""An option's value as recorded: a TOML string, number, boolean or array of strings."""

_HEADER = (
    "# What joinwright generated in this project, so it can update its own output and\n"
    "# protect your edits. Written by joinwright; commit it with your code.\n"
)
_HASH = re.compile(r"sha256:[0-9a-f]{64}")
_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")


def hash_text(text: str) -> str:
    """Return the manifest hash of ``text``: SHA-256 with line endings as ``\\n``."""
    from joinwright._workspace import normalize_newlines

    digest = hashlib.sha256(normalize_newlines(text).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


@dataclass(frozen=True)
class RunKey:
    """Which run made an entry: a generator and the options it was given.

    Options at their default value are left out (ADR-0016), so build keys with
    :meth:`from_options` or :meth:`create`, which also normalize the values.

    Args:
        generator: The generator's name.
        options: ``(name, value)`` pairs sorted by name, without ``None`` values.
    """

    generator: str
    options: tuple[tuple[str, OptionValue], ...] = ()

    @classmethod
    def create(cls, generator: str, options: Mapping[str, object] | None = None) -> "RunKey":
        """Make a key with ``options`` as given, leaving out ``None`` values.

        Values are written through their type: an ``Enum`` as its value, a ``Path`` as a
        POSIX string, a list as an array.

        Raises:
            PlanError: if a value can't be recorded (not a string, number, boolean, path,
                enum member or list of strings).
        """
        if not isinstance(generator, str) or not generator:
            raise PlanError(f"a run needs a generator name, not {generator!r}")
        items = []
        for name, value in sorted((options or {}).items()):
            if value is not None:
                items.append((name, _option_value(generator, name, value)))
        return cls(generator, tuple(items))

    @classmethod
    def from_options(cls, generator: str, options_class: type[Any], options: object) -> "RunKey":
        """Make the key for running ``generator`` with ``options``, an instance of its class.

        Options equal to their default are left out, so adding an option with a default to
        a generator doesn't change the keys of what it made before.
        """
        values = {}
        for spec in option_specs(options_class):
            value = getattr(options, spec.name)
            if spec.required or value != spec.default:
                values[spec.name] = value
        return cls.create(generator, values)

    def describe(self) -> str:
        """The run as a command line, e.g. ``route --name invoices``."""
        return f"{self.generator} {self.flags()}".rstrip()

    def flags(self) -> str:
        """The options as command line flags, e.g. ``--name invoices``."""
        parts: list[str] = []
        for name, value in self.options:
            flag = "--" + name.replace("_", "-")
            if isinstance(value, bool):
                parts.append(flag if value else "--no-" + flag[2:])
            elif isinstance(value, tuple):
                for item in value:
                    parts += [flag, shlex.quote(item)]
            else:
                parts += [flag, shlex.quote(str(value))]
        return " ".join(parts)

    def _toml(self) -> str:
        if not self.options:
            return f"{{ generator = {_string(self.generator)} }}"
        options = ", ".join(f"{_key(name)} = {_value(value)}" for name, value in self.options)
        return f"{{ generator = {_string(self.generator)}, options = {{ {options} }} }}"


def _option_value(generator: str, name: str, value: object) -> OptionValue:
    if isinstance(value, Enum):
        value = value.value
    if isinstance(value, PurePath):
        return value.as_posix()
    if isinstance(value, float) and math.isnan(value):
        raise PlanError(
            f"option {name!r} of generator {generator!r} can't be recorded in the manifest:"
            " NaN isn't equal to itself, so runs with it couldn't be matched"
        )
    if isinstance(value, str | bool | int | float):
        return value
    if isinstance(value, list | tuple) and all(isinstance(item, str) for item in value):
        return tuple(value)
    raise PlanError(
        f"option {name!r} of generator {generator!r} can't be recorded in the manifest:"
        f" {type(value).__name__} {value!r} isn't a string, number, boolean, path, enum"
        " member or list of strings"
    )


@dataclass(frozen=True)
class FileRecord:
    """A generated file, as recorded in the manifest.

    Args:
        path: The file, relative to the project root.
        hash: :func:`hash_text` of the text joinwright last wrote or recorded.
        runs: The runs that wrote it with this content, sorted.
        removed: Set once a run warned that the file was deleted by hand (ADR-0017).
        stale: Set once its last run warned that it no longer generates the file.
        adopted: Whether the file was there before joinwright (ADR-0033).
        replaced: Whether joinwright's version has replaced what was there before.
    """

    path: str
    hash: str
    runs: tuple[RunKey, ...]
    removed: bool = False
    stale: bool = False
    adopted: bool = False
    replaced: bool = False


type Value = str | int | float | bool | tuple[str, ...] | Table
"""A value in an anchor or a package op's fields."""


@dataclass(frozen=True)
class Table:
    """An inline TOML table: an anchor, or the fields of an op from a package.

    Build it with :meth:`of`, which puts ``kind`` first and the other keys in order, so
    equal tables compare equal however they were written.
    """

    items: tuple[tuple[str, Value], ...]

    @classmethod
    def of(cls, items: Mapping[str, Value]) -> "Table":
        """Make a table of ``items`` in the canonical order."""
        return cls(tuple(sorted(items.items(), key=lambda item: (item[0] != "kind", item[0]))))

    def get(self, key: str) -> Value | None:
        """The value of ``key``, or ``None``."""
        return dict(self.items).get(key)

    def toml(self) -> str:
        """The table as inline TOML, e.g. ``{ kind = "Variable", name = "ROUTES" }``."""
        if not self.items:
            return "{}"
        return "{ " + ", ".join(f"{_key(key)} = {_value(v)}" for key, v in self.items) + " }"


@dataclass(frozen=True)
class EditRecord:
    """An edit to a file, as recorded in the manifest (ADR-0016).

    Args:
        path: The file, relative to the project root.
        op: The op's class name for built-in ops (``"InsertInto"``), or
            ``"package.module:ClassName"`` for an op from a package.
        run: The run that made the edit.
        code: The code the edit inserts, for built-in ops: the import statement, the
            statements, or the value appended. For config ops, the value as JSON.
        anchor: Where, as data, or ``None`` for ``AddImport``.
        position: ``InsertInto``'s position.
        fields: The fields other than ``path`` of an op from a package.
        key: The key path a config op (``SetKey``, ``AppendToArray``, ``AddDependency``) edits.
        removed: Set once a run warned that the edit was removed by hand.
        stale: Set once its run warned that it no longer makes the edit.
        adopted: What was there before joinwright (ADR-0033): all of it (``True``), or only some
            names of an import, some keys of a mapping, or the ``"markers"`` of a region.
        replaced: Whether joinwright's version has replaced what was there before.
    """

    path: str
    op: str
    run: RunKey
    code: str | None = None
    anchor: Table | None = None
    position: str | None = None
    fields: Table | None = None
    key: tuple[str, ...] | None = None
    removed: bool = False
    stale: bool = False
    adopted: bool | tuple[str, ...] = False
    replaced: bool = False

    def sort_key(self) -> tuple[str, ...]:
        """The order of edits in the manifest."""
        tables = (table.toml() if table else "" for table in (self.anchor, self.fields))
        key = _value(self.key) if self.key is not None else ""
        return (
            self.path,
            self.run._toml(),
            self.op,
            key,
            *tables,
            self.position or "",
            self.code or "",
        )


@dataclass(frozen=True)
class Manifest:
    """Everything recorded in ``.joinwright/manifest.toml``.

    Args:
        files: The generated files, by path.
        edits: The edits to files, in any order (written sorted).
    """

    files: Mapping[str, FileRecord] = field(default_factory=dict)
    edits: tuple[EditRecord, ...] = ()

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Manifest):
            return NotImplemented
        return dict(self.files) == dict(other.files) and set(self.edits) == set(other.edits)

    __hash__ = None  # type: ignore[assignment]


def _runs_key(run: RunKey) -> str:
    return run._toml()


def sorted_runs(runs: "set[RunKey] | tuple[RunKey, ...]") -> tuple[RunKey, ...]:
    """Return ``runs`` without duplicates, in the manifest's order."""
    return tuple(sorted(set(runs), key=_runs_key))


# --- writing ---------------------------------------------------------------------------


def dumps(manifest: Manifest) -> str:
    """Return the text of ``manifest`` as it's written to disk."""
    entries: list[FileRecord | EditRecord] = [*manifest.files.values(), *manifest.edits]
    version = VERSION if any(entry.adopted or entry.replaced for entry in entries) else 1
    parts = [_HEADER, f"version = {version}\n"]
    for path in sorted(manifest.files):
        record = manifest.files[path]
        lines = ["", "[[files]]", f"path = {_string(path)}", f"hash = {_string(record.hash)}"]
        runs = [run._toml() for run in sorted_runs(record.runs)]
        if len(runs) == 1:
            lines.append(f"runs = [{runs[0]}]")
        else:
            lines += ["runs = [", *(f"  {run}," for run in runs), "]"]
        lines += _marks(record)
        parts.append("\n".join(lines) + "\n")
    for edit in sorted(set(manifest.edits), key=EditRecord.sort_key):
        lines = ["", "[[edits]]", f"path = {_string(edit.path)}", f"op = {_string(edit.op)}"]
        if edit.key is not None:
            lines.append(f"key = {_value(edit.key)}")
        if edit.anchor is not None:
            lines.append(f"anchor = {edit.anchor.toml()}")
        if edit.position is not None:
            lines.append(f"position = {_string(edit.position)}")
        if edit.fields is not None:
            lines.append(f"fields = {edit.fields.toml()}")
        if edit.code is not None:
            lines.append(f"code = {_code(edit.code)}")
        lines.append(f"run = {edit.run._toml()}")
        lines += _marks(edit)
        parts.append("\n".join(lines) + "\n")
    return "".join(parts)


def _marks(record: FileRecord | EditRecord) -> list[str]:
    marks = {name: getattr(record, name) for name in ("adopted", "replaced", "removed", "stale")}
    return [f"{name} = {_value(value)}" for name, value in marks.items() if value]


def _code(code: str) -> str:
    """Code as a TOML string; multi-line code as a multi-line string, so it reads as code."""
    if "\n" not in code:
        return _string(code)
    escaped = []
    quotes = 0  # in a row, unescaped: three would end the string, and so would one at its end
    for index, char in enumerate(code):
        quotes = quotes + 1 if char == '"' else 0
        if quotes == 3 or (quotes and index == len(code) - 1):
            escaped.append('\\"')
            quotes = 0
        elif char == "\\":
            escaped.append("\\\\")
        elif char in "\n\t":
            escaped.append(char)
        elif ord(char) < 0x20 or ord(char) == 0x7F:
            escaped.append(f"\\u{ord(char):04x}")
        else:
            escaped.append(char)
    return f'"""\n{"".join(escaped)}"""'


_ESCAPES = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f"}
_ESCAPES["\r"] = "\\r"


def _string(text: str) -> str:
    escaped = []
    for char in text:
        if char in _ESCAPES:
            escaped.append(_ESCAPES[char])
        elif ord(char) < 0x20 or ord(char) == 0x7F:
            escaped.append(f"\\u{ord(char):04x}")
        else:
            escaped.append(char)
    return '"' + "".join(escaped) + '"'


def _key(name: str) -> str:
    return name if _BARE_KEY.fullmatch(name) else _string(name)


def _value(value: Value) -> str:
    if isinstance(value, Table):
        return value.toml()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, tuple):
        return "[" + ", ".join(_string(item) for item in value) + "]"
    if isinstance(value, float) and math.isinf(value):
        return "inf" if value > 0 else "-inf"
    return repr(value)


# --- reading ---------------------------------------------------------------------------


def loads(text: str) -> Manifest:
    """Parse the text of a manifest.

    Raises:
        ManifestError: if it isn't valid TOML, doesn't have the expected fields, or has a
            newer ``version`` than this joinwright reads.
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise _invalid(str(exc)) from exc
    version = data.get("version")
    if isinstance(version, int) and not isinstance(version, bool) and version > VERSION:
        from joinwright import __version__

        raise ManifestError(
            f"{MANIFEST_PATH} has version {version}, but this joinwright ({__version__})"
            f" only reads versions up to {VERSION}.",
            hint="Upgrade joinwright to work on this project.",
        )
    if isinstance(version, bool) or version not in range(1, VERSION + 1):
        raise _invalid(f"'version' must be a number from 1 to {VERSION}, not {version!r}")
    _no_unknown(data, {"version", "files", "edits"}, "the top level")
    files: dict[str, FileRecord] = {}
    for index, entry in enumerate(_list(data, "files", "the top level")):
        where = f"files[{index}]"
        if not isinstance(entry, dict):
            raise _invalid(f"{where} must be a table")
        record = _file_record(entry, where)
        if record.path in files:
            raise _invalid(f"{where}: {record.path!r} is recorded twice")
        files[record.path] = record
    edits = []
    for index, entry in enumerate(_list(data, "edits", "the top level")):
        where = f"edits[{index}]"
        if not isinstance(entry, dict):
            raise _invalid(f"{where} must be a table")
        edits.append(_edit_record(entry, where))
    return Manifest(files, tuple(edits))


_EDIT_FIELDS = {
    "path",
    "op",
    "run",
    "code",
    "key",
    "anchor",
    "position",
    "fields",
    "removed",
    "stale",
    "adopted",
    "replaced",
}
_POSITIONS = ("start", "end", "before", "after")


def _edit_record(entry: dict[str, Any], where: str) -> EditRecord:
    _no_unknown(entry, _EDIT_FIELDS, where)
    position = entry.get("position")
    if position is not None and position not in _POSITIONS:
        raise _invalid(f"{where}.position must be one of {', '.join(_POSITIONS)}")
    code = entry.get("code")
    if code is not None and not isinstance(code, str):
        raise _invalid(f"{where}.code must be a string, not {code!r}")
    if (
        code is not None
        and "\n" in code
        and code.endswith('""\\"')
        and entry.get("op") in ("InsertInto", "AppendToList")
    ):
        # 0.2.0 and earlier wrote code that ends in three quotes with a backslash too many. No
        # code can really end like this: the quotes would leave a string open.
        code = f'{code[:-2]}"'
    key = entry.get("key")
    if key is not None and not (
        isinstance(key, list) and key and all(isinstance(part, str) and part for part in key)
    ):
        raise _invalid(f"{where}.key must be a non-empty array of non-empty strings")
    if "run" not in entry:
        raise _invalid(f"{where}.run is missing")
    return EditRecord(
        _required_str(entry, "path", where),
        _required_str(entry, "op", where),
        _run_key(entry["run"], f"{where}.run"),
        code=code,
        key=tuple(key) if key is not None else None,
        anchor=_table(entry, "anchor", where),
        position=position,
        fields=_table(entry, "fields", where),
        removed=_flag(entry, "removed", where),
        stale=_flag(entry, "stale", where),
        adopted=_adopted(entry, where),
        replaced=_flag(entry, "replaced", where),
    )


def _table(entry: dict[str, Any], key: str, where: str) -> Table | None:
    value = entry.get(key)
    if value is None:
        return None
    converted = _table_value(value, f"{where}.{key}")
    if not isinstance(converted, Table):
        raise _invalid(f"{where}.{key} must be a table")
    return converted


def _table_value(value: object, where: str) -> Value:
    if isinstance(value, dict):
        return Table.of({key: _table_value(item, f"{where}.{key}") for key, item in value.items()})
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return tuple(value)
    if isinstance(value, float) and math.isnan(value):
        raise _invalid(f"{where} can't be nan")
    if isinstance(value, str | int | float | bool):
        return value
    raise _invalid(f"{where} must be a string, number, boolean, table or array of strings")


def _file_record(entry: dict[str, Any], where: str) -> FileRecord:
    known = {"path", "hash", "runs", "removed", "stale", "adopted", "replaced"}
    _no_unknown(entry, known, where)
    path = _required_str(entry, "path", where)
    digest = _required_str(entry, "hash", where)
    if not _HASH.fullmatch(digest):
        raise _invalid(f"{where}.hash must be 'sha256:' and 64 hex digits, not {digest!r}")
    runs = _list(entry, "runs", where)
    if not runs:
        raise _invalid(f"{where}.runs must list at least one run")
    keys = tuple(_run_key(run, f"{where}.runs[{i}]") for i, run in enumerate(runs))
    return FileRecord(
        path,
        digest,
        sorted_runs(keys),
        removed=_flag(entry, "removed", where),
        stale=_flag(entry, "stale", where),
        adopted=_flag(entry, "adopted", where),
        replaced=_flag(entry, "replaced", where),
    )


def _run_key(run: object, where: str) -> RunKey:
    if not isinstance(run, dict):
        raise _invalid(f'{where} must be a table like {{ generator = "name" }}')
    _no_unknown(run, {"generator", "options"}, where)
    generator = _required_str(run, "generator", where)
    options = run.get("options", {})
    if not isinstance(options, dict):
        raise _invalid(f"{where}.options must be a table")
    try:
        return RunKey.create(generator, options)
    except PlanError as exc:
        raise _invalid(f"{where}: {exc}") from exc


def _invalid(problem: str) -> ManifestError:
    return ManifestError(
        f"Can't read {MANIFEST_PATH}: {problem}.",
        hint="Fix it, or restore it from version control; joinwright won't overwrite a"
        " manifest it can't read.",
    )


def _no_unknown(table: dict[str, Any], known: set[str], where: str) -> None:
    unknown = sorted(set(table) - known)
    if unknown:
        raise _invalid(f"unknown field {unknown[0]!r} in {where}")


def _list(table: dict[str, Any], key: str, where: str) -> list[Any]:
    value = table.get(key, [])
    if not isinstance(value, list):
        raise _invalid(f"{key!r} in {where} must be an array")
    return value


def _required_str(table: dict[str, Any], key: str, where: str) -> str:
    value = table.get(key)
    if not isinstance(value, str) or not value:
        raise _invalid(f"{where}.{key} must be a non-empty string, not {value!r}")
    return value


def _adopted(table: dict[str, Any], where: str) -> bool | tuple[str, ...]:
    value = table.get("adopted")
    if isinstance(value, list) and value and all(isinstance(part, str) for part in value):
        return tuple(value)
    if isinstance(value, list):
        raise _invalid(f"{where}.adopted must be true, or a non-empty array of strings")
    return _flag(table, "adopted", where)


def _flag(table: dict[str, Any], key: str, where: str) -> bool:
    value = table.get(key, False)
    if not isinstance(value, bool):
        raise _invalid(f"{where}.{key} must be true or false, not {value!r}")
    return value
