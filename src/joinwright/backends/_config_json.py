"""The JSON edit backend: config ops on ``.json`` files (ADR-0020).

The edit is made on plain data (the standard library's ``json``), and then written back
by splicing: a small parser finds where each value is in the text, and only the values
the edit changed are rewritten. Everything else stays as it was, byte for byte: key
order, indentation, arrays kept on one line, escapes, the final newline.

New members and elements follow the layout around them: one per line, at the indentation
of their siblings, in an object or array written over several lines; on the same line,
with the separators the file uses, in one written on one line. New objects and arrays
are written over several lines, as ``JSON.stringify(value, null, indent)`` and npm do,
except inside one written on one line. Strings are written as they are, not escaped to
ASCII.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from joinwright.backends._config import Chain, ConfigBackend, last_index, same_value
from joinwright.backends._cutting import cut_item
from joinwright.errors import ParseError
from joinwright.ops._config import AppendToArray, ConfigValue, SetKey

__all__ = ["JsonBackend"]


class JsonBackend(ConfigBackend):
    """Applies :class:`~joinwright.ops.SetKey` and :class:`~joinwright.ops.AppendToArray`
    to JSON files."""

    name = "json"
    comments = False
    extensions = (".json",)
    table = "object"

    def load(self, source: str, path: str) -> Any:
        """Parse ``source`` into plain data. It's valid: :meth:`validate` ran first."""
        return json.loads(source)

    def dump(self, document: Any, source: str) -> str:
        """Write ``document`` back into ``source``, changing only the values that changed."""
        root = _Parser(source).document()
        text = _Splicer(source, _Style.of(source, root)).render(root, document)
        return source[: root.start] + text + source[root.end :]

    def validate(self, source: str, path: str) -> None:
        """Check ``source`` is valid JSON.

        Raises:
            ParseError: naming ``path``, the line and the column.
        """
        try:
            json.loads(source)
        except json.JSONDecodeError as exc:
            hint = f"Fix the syntax error in {path} and run again."
            if re.search(r"^\s*//|/\*", source, re.MULTILINE):
                hint = (
                    f"{path} looks like it has comments, which JSON doesn't allow;"
                    " joinwright doesn't edit JSON with comments (JSONC) yet."
                )
            raise ParseError(
                f"{path!r} isn't valid JSON: line {exc.lineno}, column {exc.colno}: {exc.msg}",
                hint=hint,
            ) from exc

    def data(self, source: str) -> object:
        """Parse ``source``."""
        return json.loads(source)

    def cut(self, source: str, op: SetKey | AppendToArray) -> str:
        """Cut the member or element out of the text."""
        document = json.loads(source)
        node = _Parser(source).document()
        for key in op.keys[:-1]:
            node, document = _member(node, key).value, document[key]
        if isinstance(op, SetKey):
            index = node.members.index(_member(node, op.keys[-1]))
            spans = [(member.start, member.value.end) for member in node.members]
        else:
            node = _member(node, op.keys[-1]).value
            index = last_index(document[op.keys[-1]], op.value)
            spans = [(element.start, element.end) for element in node.elements]
        if len(spans) == 1:
            return source[: node.start + 1] + source[node.end - 1 :]
        return cut_item(source, spans, index, comment=None)

    def new_table(self, chain: Chain, key: str, *, last: bool) -> None:
        """An empty object."""
        chain[-1][0][key] = {}

    def new_value(self, value: ConfigValue, parent: object) -> object:
        """``value`` as plain data, with lists for tuples."""
        if isinstance(value, Mapping):
            return {key: self.new_value(item, None) for key, item in value.items()}
        if isinstance(value, tuple):
            return [self.new_value(item, None) for item in value]
        return value


# --- where values are in the text ------------------------------------------------------


@dataclass
class _Node:
    """A value in the text: ``source[start:end]``, with its members or elements."""

    start: int
    end: int
    kind: str  # "object", "array" or "scalar"
    members: list["_Member"] = field(default_factory=list)
    elements: list["_Node"] = field(default_factory=list)


@dataclass
class _Member:
    """A member of an object: its key, where the key starts and ends, and its value."""

    key: str
    start: int
    key_end: int
    value: _Node


_SCALAR = re.compile(r'"(?:[^"\\]|\\.)*"|-?[0-9][0-9.eE+-]*|true|false|null')
_SPACE = re.compile(r"[ \t\r\n]*")


class _Parser:
    """Finds where each value is in valid JSON text."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.pos = 0

    def document(self) -> _Node:
        self._space()
        return self._value()

    def _space(self) -> None:
        match = _SPACE.match(self.source, self.pos)
        assert match is not None  # it matches the empty string
        self.pos = match.end()

    def _value(self) -> _Node:
        start = self.pos
        char = self.source[start]
        if char == "{":
            node = _Node(start, start, "object")
            self.pos += 1
            self._space()
            while self.source[self.pos] != "}":
                key_start = self.pos
                key = self._scalar()
                key_end = self.pos
                self._space()
                self.pos += 1  # :
                self._space()
                node.members.append(_Member(json.loads(key), key_start, key_end, self._value()))
                self._space()
                if self.source[self.pos] == ",":
                    self.pos += 1
                    self._space()
        elif char == "[":
            node = _Node(start, start, "array")
            self.pos += 1
            self._space()
            while self.source[self.pos] != "]":
                node.elements.append(self._value())
                self._space()
                if self.source[self.pos] == ",":
                    self.pos += 1
                    self._space()
        else:
            self._scalar()
            return _Node(start, self.pos, "scalar")
        self.pos += 1  # } or ]
        node.end = self.pos
        return node

    def _scalar(self) -> str:
        match = _SCALAR.match(self.source, self.pos)
        assert match is not None  # the text is valid JSON
        self.pos = match.end()
        return match.group()


# --- writing changes back --------------------------------------------------------------


@dataclass(frozen=True)
class _Style:
    """How the file is written: its indentation and separators."""

    indent: str = "  "
    colon: str = ": "
    comma: str = ", "  # between items on one line

    @classmethod
    def of(cls, source: str, root: _Node) -> "_Style":
        """The style of ``source``, from the first place that shows each part of it."""
        indent = colon = comma = None
        nodes = [root]
        while nodes:
            node = nodes.pop(0)
            if node.members and colon is None:
                member = node.members[0]
                colon = source[member.key_end : member.value.start]
            starts, ends = _starts(node), _ends(node)
            text = source[node.start : node.end]
            if starts and "\n" in source[node.start : starts[0]] and indent is None:
                outer = _line_indent(source, node.start)
                indent = _line_indent(source, starts[0]).removeprefix(outer) or None
            if len(starts) > 1 and "\n" not in text and comma is None:
                comma = source[ends[0] : starts[1]]
            nodes += [member.value for member in node.members] + node.elements
        return cls(indent or cls.indent, colon or cls.colon, comma or cls.comma)


class _Splicer:
    def __init__(self, source: str, style: _Style) -> None:
        self.source = source
        self.style = style
        self.multiline = "\n" in source.strip()

    def render(self, node: _Node, value: object) -> str:
        """The text for ``node`` with the new ``value``, keeping what didn't change."""
        text = self.source[node.start : node.end]
        old = json.loads(text)
        if same_value(old, value):
            return text
        if (
            node.kind == "object"
            and isinstance(value, dict)
            and list(value)[: len(old)] == list(old)
        ):
            return self._object(node, value)
        if (  # an edit only appends to an array
            node.kind == "array"
            and isinstance(value, list)
            and len(value) >= len(old)
            and all(same_value(a, b) for a, b in zip(old, value, strict=False))
        ):
            return self._array(node, value)
        return self._fresh(value, _line_indent(self.source, node.start), self._expand(node))

    def _object(self, node: _Node, value: dict[str, Any]) -> str:
        last = {member.key: member.value for member in node.members}  # duplicates: the last
        pieces: list[tuple[int, int, str]] = []  # (start, end, text) to splice
        for key, child in last.items():
            new = self.render(child, value[key])
            if new != self.source[child.start : child.end]:
                pieces.append((child.start, child.end, new))
        added = [self._member(key, item, node) for key, item in value.items() if key not in last]
        return self._splice(node, pieces, added)

    def _array(self, node: _Node, value: list[Any]) -> str:
        indent, expand = self._item_indent(node), self._expand(node)
        added = [self._fresh(item, indent, expand) for item in value[len(node.elements) :]]
        return self._splice(node, [], added)

    def _member(self, key: str, value: object, node: _Node) -> str:
        indent = self._item_indent(node)
        name = json.dumps(key, ensure_ascii=False)
        return name + self.style.colon + self._fresh(value, indent, self._expand(node))

    def _splice(self, node: _Node, pieces: list[tuple[int, int, str]], added: list[str]) -> str:
        """``node``'s text with ``pieces`` replaced and ``added`` items after the last one."""
        source = self.source
        ends = _ends(node)
        if added:
            expand = self._expand(node)
            outer = _line_indent(source, node.start)
            if ends:  # after the last item
                indent = self._item_indent(node)
                joiner = ",\n" + indent if expand else self.style.comma
                text = joiner + joiner.join(added)
                pieces.append((ends[-1], ends[-1], text))
            else:  # replace the inside of an empty object or array
                inner = outer + self.style.indent
                if expand:
                    text = "\n" + inner + (",\n" + inner).join(added) + "\n" + outer
                else:
                    text = self.style.comma.join(added)
                pieces.append((node.start + 1, node.end - 1, text))
        out, pos = [], node.start
        for start, end, text in sorted(pieces):
            out += [source[pos:start], text]
            pos = end
        out.append(source[pos : node.end])
        return "".join(out)

    def _expand(self, node: _Node) -> bool:
        """Whether items in ``node`` go one per line: it has several lines, or is empty in a
        file that has."""
        text = self.source[node.start : node.end]
        if "\n" in text:
            return True
        empty = not node.members and not node.elements
        return empty and self.multiline

    def _item_indent(self, node: _Node) -> str:
        """The indentation of an item in ``node``: its siblings', or one step in."""
        starts = _starts(node)
        if starts and "\n" in self.source[node.start : starts[0]]:
            return _line_indent(self.source, starts[0])
        return _line_indent(self.source, node.start) + self.style.indent

    def _fresh(self, value: object, indent: str, expand: bool) -> str:
        """``value`` as new text, for a place at ``indent``."""
        if not expand or not isinstance(value, dict | list) or not value:
            separators = (self.style.comma, self.style.colon)
            return json.dumps(value, ensure_ascii=False, separators=separators)
        text = json.dumps(
            value,
            ensure_ascii=False,
            indent=self.style.indent,
            separators=(",", self.style.colon),
        )
        return text.replace("\n", "\n" + indent)


def _member(node: _Node, key: str) -> _Member:
    """The member of an object that counts for ``key``: the last."""
    return next(member for member in reversed(node.members) if member.key == key)


def _starts(node: _Node) -> list[int]:
    return [member.start for member in node.members] or [item.start for item in node.elements]


def _ends(node: _Node) -> list[int]:
    return [member.value.end for member in node.members] or [item.end for item in node.elements]


def _line_indent(source: str, pos: int) -> str:
    """The whitespace at the start of the line ``pos`` is on."""
    line_start = source.rfind("\n", 0, pos) + 1
    line = source[line_start:pos]
    return line[: len(line) - len(line.lstrip(" \t"))]
