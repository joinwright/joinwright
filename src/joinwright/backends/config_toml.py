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
from tomlkit.items import AoT, Array, InlineTable, Table

from joinwright.backends._config import Chain, ConfigBackend, show
from joinwright.errors import ConflictError, ParseError
from joinwright.ops.config import AppendToArray, ConfigValue, format_key

__all__ = ["TomlBackend"]


class TomlBackend(ConfigBackend):
    """Applies :class:`~joinwright.ops.SetKey` and :class:`~joinwright.ops.AppendToArray`
    to TOML files."""

    name = "toml"
    extensions = (".toml",)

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

    def finish(self, root: MutableMapping[str, Any], created: list[tuple[str, ...]]) -> None:
        """End each new section with a blank line, before whatever comes after it."""
        for keys in created:
            table: Any = root
            for key in keys:
                table = table[key]
            if isinstance(table, Table) and not table.is_super_table():
                table.add(tomlkit.nl())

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

    def append(self, array: Any, op: AppendToArray) -> None:
        """Append to an array, keeping it on one line or one element per line.

        Raises:
            ConflictError: for an array of tables (``[[servers]]``).
        """
        if isinstance(array, AoT):
            raise ConflictError(
                f"AppendToArray {op.path!r}: {format_key(op.keys)} is an array of tables"
                f" ([[{format_key(op.keys)}]]), and joinwright doesn't append to those, so"
                f" {show(op.value)} can't be appended to it",
                hint=f"Add the table to {op.path} by hand.",
            )
        assert isinstance(array, Array)
        array.append(self.new_value(op.value, array))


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
