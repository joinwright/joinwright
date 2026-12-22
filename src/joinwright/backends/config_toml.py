"""The TOML edit backend: config ops on ``.toml`` files, with tomlkit (ADR-0019).

tomlkit keeps everything it doesn't change: comments, blank lines, key order, quoting and
the layout of arrays. A new table on the way to a key becomes a section
(``[tool.ruff]``), or an inline table inside a table written with dotted keys
(``tool.ruff.line-length = 88``) or an inline table. Dicts are written as inline tables
(``app = { workspace = true }``).
"""

import tomllib
from collections.abc import Mapping, MutableMapping
from typing import Any

import tomlkit
from tomlkit.container import Container
from tomlkit.items import AoT, Array, InlineTable, Null, String, StringType, Table, Whitespace

from joinwright.backends._config import Chain, ConfigBackend, ConfigOp, plain, show
from joinwright.errors import ConflictError, ParseError
from joinwright.ops.config import (
    AddDependency,
    AppendToArray,
    ConfigValue,
    format_key,
    package_name,
)
from joinwright.plan import Operation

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
            ConflictError: also if ``op`` adds a dependency under ``project`` where that would
                make the file invalid: without a ``[project]`` table, whose name is required,
                or to a list that ``dynamic`` says comes from somewhere else.
        """
        root = super().root(document, op)
        if not isinstance(op, AddDependency) or op.keys[0] != "project":
            return root
        label = f"AddDependency {op.path!r}: {show(op.requirement)} can't be added to"
        name = format_key(op.keys)
        if "project" not in root:
            raise ConflictError(
                f"{label} {name}: the file has no [project] table, and one with only"
                " dependencies isn't valid",
                hint=f"Add {show(op.requirement)} where the project keeps its dependencies, or"
                f" add a [project] table with a name and version to {op.path} and run again.",
            )
        project = plain(root["project"])
        dynamic = project.get("dynamic") if isinstance(project, Mapping) else None
        if isinstance(dynamic, list) and set(op.keys[1:2]) & set(dynamic):
            raise ConflictError(
                f"{label} {name}: project.dynamic lists {op.keys[1]!r}, so they're defined"
                " outside [project]",
                hint=f"Add {show(op.requirement)} where the project defines them, e.g. the file"
                " named in [tool.setuptools.dynamic].",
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
            if not items or not isinstance(items[-1], Whitespace):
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
