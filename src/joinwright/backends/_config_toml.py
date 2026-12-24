"""The TOML edit backend: config ops on ``.toml`` files, with tomlkit (ADR-0019).

tomlkit keeps everything it doesn't change: comments, blank lines, key order, quoting and
the layout of arrays. A new table on the way to a key becomes a section
(``[tool.ruff]``), or an inline table inside a table written with dotted keys
(``tool.ruff.line-length = 88``) or an inline table. Dicts are written as inline tables
(``app = { workspace = true }``).
"""

import re
import tomllib
from collections.abc import Iterator, Mapping, MutableMapping, Sequence
from typing import Any

import tomlkit
from tomlkit.container import Container
from tomlkit.items import AoT, Array, InlineTable, Null, String, StringType, Table, Whitespace

from joinwright._plan import Operation
from joinwright.backends._config import (
    FENCE,
    Chain,
    ConfigBackend,
    ConfigOp,
    end_of_value,
    last_index,
    plain,
    show,
    unfenced,
)
from joinwright.backends._cutting import cut_item, cut_only
from joinwright.errors import ConflictError, NotApplicableError, ParseError
from joinwright.ops._config import (
    AddDependency,
    AppendToArray,
    ConfigValue,
    SetKey,
    format_key,
    package_name,
)

__all__ = ["TomlBackend"]


class TomlBackend(ConfigBackend):
    """Applies :class:`~joinwright.ops.SetKey`, :class:`~joinwright.ops.AppendToArray` and
    :class:`~joinwright.ops.AddDependency` to TOML files."""

    name = "toml"
    extensions = (".toml",)

    def supports(self, op: Operation) -> bool:
        """Return whether ``op`` is a config op, or adds a Python dependency."""
        return isinstance(op, AddDependency) or super().supports(op)

    def identity(self, op: Operation) -> str | None:
        """As for any config op; a dependency is identified by its package's name."""
        if isinstance(op, AddDependency):
            return f"dependency {package_name(op.requirement)!r}"
        return super().identity(op)

    def contains(self, array: Any, op: AppendToArray | AddDependency) -> bool:
        """Whether the value is there, or for a dependency, any requirement for its package."""
        if isinstance(op, AddDependency):
            name = package_name(op.requirement)
            return any(package_name(plain(item)) == name for item in array)
        return super().contains(array, op)

    def root(self, document: Any, op: ConfigOp) -> MutableMapping[str, Any]:
        """The top-level table.

        Raises:
            NotApplicableError: if ``op`` adds a dependency under ``project`` where that would
                make the file invalid: without a ``[project]`` table, whose name is required,
                or to a list that ``dynamic`` says comes from somewhere else.
        """
        root = super().root(document, op)
        if not isinstance(op, AddDependency) or op.keys[0] != "project":
            return root
        reason = None
        if "project" not in root:
            reason = "the file has no [project] table"
        else:
            project = plain(root["project"])
            dynamic = project.get("dynamic") if isinstance(project, Mapping) else None
            if isinstance(dynamic, list) and len(op.keys) > 1 and op.keys[1] in dynamic:
                reason = f"project.dynamic lists {show(op.keys[1])}, so they're defined elsewhere"
        if reason is not None:
            name = package_name(op.requirement)
            raise NotApplicableError(
                f"didn't add {name} to {format_key(op.keys)} in {op.path}: {reason}. If the"
                f" project doesn't depend on {name} yet, add {show(op.requirement)} where it"
                " keeps its dependencies."
            )
        return root

    def load(self, source: str, path: str) -> Any:
        """Parse ``source`` with tomlkit. It's valid: :meth:`validate` ran first."""
        return tomlkit.parse(source)

    def dump(self, document: Any, source: str) -> str:
        """Write the document back, ending in one newline unless ``source`` ended in more."""
        text = tomlkit.dumps(document)
        if not source.endswith("\n\n"):
            text = text.rstrip("\n") + "\n"
        return text

    def validate(self, source: str, path: str) -> None:
        """Check ``source`` is valid TOML, with the standard library's parser.

        Raises:
            ParseError: naming ``path``, the line and the column.
        """
        try:
            tomllib.loads(source)
        except tomllib.TOMLDecodeError as exc:
            raise ParseError(
                f"{path!r} isn't valid TOML: {exc}",
                hint=f"Fix the syntax error in {path} and run again.",
            ) from exc

    def fence(self, source: str, op: SetKey) -> str | None:
        """A table below the one replaced, and below each table in it."""
        lines = source.splitlines(keepends=True)
        headers = list(_headers(lines))
        fenced = list(lines)
        count = 0
        if not headers:
            return None
        ends = [*(number for number, _ in headers[1:]), len(lines)]
        for index, ((first, keys), end) in reversed(
            list(enumerate(zip(headers, ends, strict=True)))
        ):
            following = headers[index + 1][1] if index + 1 < len(headers) else ()
            size = len(op.keys)
            if keys[:size] != op.keys or following[:size] == op.keys:
                continue
            start = end_of_value(lines, first, end)
            if start < end:
                name = tomlkit.key([*op.keys[:-1], f"{FENCE}{count}"]).as_string()
                fenced.insert(start, f"[{name}]\n")
                count += 1
        return "".join(fenced) if count else None

    def cut(self, source: str, op: SetKey | AppendToArray) -> str:
        """Remove it with tomlkit, and tidy what it leaves in an inline table or array."""
        fenced = self.fence(source, op) if isinstance(op, SetKey) else None
        text = source if fenced is None else fenced
        document = tomlkit.parse(text)
        parent: Any = document
        for key in op.keys[:-1]:
            parent = parent[key]
        key = op.keys[-1]
        if isinstance(op, SetKey):
            _delete(parent, key)
        else:
            array = parent[key]
            if isinstance(array, AoT):
                raise ConflictError("it's a table of its own, in an array of tables")
            parent[key] = _array_without(array, last_index(array, op.value))
        result = tomlkit.dumps(document)
        if fenced is not None:
            result = unfenced(result)
        return result if source.startswith("\n") else result.lstrip("\n")

    def replace(self, source: str, old: Operation, new: Operation) -> str:
        """Return ``source`` with one element of an array in the place of another.

        It's for requirements; see :class:`~joinwright.backends._base.EditBackend`.
        """
        assert isinstance(old, AppendToArray) and isinstance(new, AppendToArray)
        document = tomlkit.parse(source)
        array: Any = document
        for key in old.keys:
            array = array[key]
        index = last_index(array, old.value)
        array[index] = self.restyle(self.new_value(new.value, array), array[index])
        return tomlkit.dumps(document)

    def data(self, source: str) -> object:
        """Parse ``source`` with the standard library's parser."""
        return tomllib.loads(source)

    def new_table(self, chain: Chain, key: str, *, last: bool) -> None:
        """A section, unless the tables above are dotted keys or inline: then inline."""
        parent = chain[-1][0]
        if any(_inline(table, name) for table, name in chain[:-1]) or isinstance(
            parent, InlineTable
        ):
            parent[key] = tomlkit.inline_table()
        elif last:
            parent[key] = tomlkit.table()
        else:
            parent[key] = tomlkit.table(is_super_table=True)  # no empty [tool] heading

    def finish(self, root: MutableMapping[str, Any], sections: list[tuple[str, ...]]) -> None:
        """End each section the edit changed the end of with a blank line, if it has none."""
        for keys in sections:
            table: Any = root
            for key in keys:
                table = table[key]
            if not isinstance(table, Table):
                continue  # inline
            items = [item for _key, item in table.value.body if not isinstance(item, Null)]
            # A table at its end has its own layout, which the edit didn't change.
            if not items or not isinstance(items[-1], Whitespace | Table | AoT):
                table.add(tomlkit.nl())

    def restyle(self, item: object, existing: object) -> object:
        """A string replacing a literal string (``'...'``) is literal too, if it can be."""
        if isinstance(existing, String) and isinstance(item, String):
            return _string_like(str(item), [existing])
        return item

    def new_value(self, value: ConfigValue, parent: object) -> object:
        """``value`` as a tomlkit item; dicts as inline tables, at any depth."""
        if isinstance(value, Mapping):
            table = tomlkit.inline_table()
            for key, item in value.items():
                table[key] = self.new_value(item, table)
            return table
        if isinstance(value, tuple):
            array = tomlkit.array()
            for item in value:
                array.append(self.new_value(item, array))
            return array
        return tomlkit.item(value)

    def append(self, array: Any, op: AppendToArray | AddDependency) -> None:
        """Append to an array, keeping it on one line or one element per line.

        Raises:
            ConflictError: for an array of tables (``[[servers]]``).
        """
        if isinstance(array, AoT):
            raise ConflictError(
                f"{type(op).__name__} {op.path!r}: {format_key(op.keys)} is an array of tables"
                f" ([[{format_key(op.keys)}]]), and joinwright doesn't append to those, so"
                f" {show(op.value)} can't be appended to it",
                hint=f"Add the table to {op.path} by hand.",
            )
        assert isinstance(array, Array)
        item = self.new_value(op.value, array)
        if isinstance(item, String):  # follow the quotes of the strings already there
            item = _string_like(str(item), [value for value in array if isinstance(value, String)])
        if not array and "\n" in array.as_string():
            array.multiline(True)  # an empty array on several lines: one element per line
        array.append(item)


def _delete(parent: Any, key: str) -> None:
    """Delete ``parent[key]``; in an inline table, with the comma and space that go with it."""
    if isinstance(parent, InlineTable):
        body = parent.value.body
        entries = [i for i, (name, _) in enumerate(body) if name is not None]
        at = next(i for i in entries if body[i][0] == key)
        position = entries.index(at)
        if at != entries[-1]:
            gone = range(at, entries[position + 1])
        elif position:
            gone = range(entries[position - 1] + 1, len(body))
        else:
            gone = range(len(body))
        space = body[0][1].as_string() if at == entries[-1] and position else ""
        for i in gone:
            if i != at:
                body[i] = (None, Whitespace(""))
        del parent[key]
        if not space.strip():  # "{ a = 1, b = 2}" becomes "{ a = 1 }"
            body.append((None, Whitespace(space)))
        return
    del parent[key]


def _array_without(array: Array, index: int) -> Any:
    """``array`` without the element at ``index``, in the layout it has."""
    text, spans, position = array.as_string(), list[tuple[int, int]](), 1
    for item in array:
        between = _BETWEEN.match(text, position)
        assert between is not None  # it matches the empty string
        start = between.end()
        position = start + len(item.as_string())
        spans.append((start, position))
    text = cut_item(text, spans, index) if len(spans) > 1 else cut_only(text, spans[0])
    return tomlkit.parse(f"array = {text}\n")["array"]


_BETWEEN = re.compile(r"(?:[\s,]|#[^\n]*)*")


def _headers(lines: Sequence[str]) -> Iterator[tuple[int, tuple[str, ...]]]:
    """The line and the keys of each ``[table]`` and ``[[array of tables]]``."""
    start = 0  # of the table the line is in
    for number, line in enumerate(lines):
        if not line.lstrip().startswith("["):
            continue
        try:
            table: Any = tomllib.loads(line)
            tomllib.loads("".join(lines[start:number]))
        except tomllib.TOMLDecodeError:  # it's in an array or string over several lines
            continue
        start = number
        keys = []
        while table:
            ((key, table),) = table.items()
            keys.append(key)
            if isinstance(table, list):
                table = table[0]
        yield number, tuple(keys)


def _string_like(value: str, neighbors: list[String]) -> String:
    """``value`` as a literal string if all ``neighbors`` are, and it can be one."""
    literal = (
        bool(neighbors)
        and all(neighbor.type is StringType.SLL for neighbor in neighbors)
        and value.isprintable()
        and "'" not in value
    )
    return tomlkit.string(value, literal=literal)


def _inline(table: Any, key: str) -> bool:
    """Whether ``table[key]`` is written with dotted keys or as an inline table."""
    if isinstance(table, InlineTable):
        return True
    body = table.body if isinstance(table, Container) else None
    if isinstance(table, Table):
        body = table.value.body
    for item_key, _item in body or ():
        if item_key is not None and item_key.key == key and item_key.is_dotted():
            return True
    return False
