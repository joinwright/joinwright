"""What backends built on tree-sitter share (ADR-0026).

tree-sitter only parses: it finds nodes and says where they are, as byte offsets. An edit
is therefore a few :class:`Splice` s of the file's text, and every byte outside them stays as
it was. A :class:`Tree` is a parsed file and the helpers to read it.

Nothing here imports tree-sitter, which is in the extras of the languages that need it.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tree_sitter import Node

__all__ = ["Splice", "Tree", "append_items"]


@dataclass(frozen=True)
class Splice:
    """Put ``text`` in place of the bytes from ``start`` to ``end``."""

    start: int
    end: int
    text: str


@dataclass(frozen=True)
class Tree:
    """A parsed file: its text in UTF-8, and its syntax tree."""

    source: bytes
    root: "Node"

    def text(self, node: "Node") -> str:
        """The source of ``node``."""
        return self.source[node.start_byte : node.end_byte].decode()

    def line_end(self, offset: int) -> int:
        """The end of the line ``offset`` is on, before its line break."""
        end = self.source.find(b"\n", offset)
        return len(self.source) if end == -1 else end

    def indentation(self, offset: int) -> str:
        """The spaces and tabs that start the line ``offset`` is on."""
        start = self.source.rfind(b"\n", 0, offset) + 1
        line = self.source[start : self.line_end(offset)].decode()
        return line[: len(line) - len(line.lstrip(" \t"))]

    def starts_line(self, offset: int) -> bool:
        """Whether there's nothing before ``offset`` on its line."""
        return not self.source[self.source.rfind(b"\n", 0, offset) + 1 : offset].strip()

    def same_line(self, start: int, end: int) -> bool:
        """Whether there's no line break between two offsets."""
        return b"\n" not in self.source[start:end]

    def problem(self) -> "tuple[int, int] | None":
        """The line and column of the first thing that doesn't parse, counting from 1."""
        if not self.root.has_error:
            return None
        node = self.root
        while not (node.is_error or node.is_missing):
            node = next(child for child in node.children if child.has_error or child.is_missing)
        start = self.source.rfind(b"\n", 0, node.start_byte) + 1
        column = len(self.source[start : node.start_byte].decode()) + 1
        return node.start_point[0] + 1, column

    def spliced(self, splices: Iterable[Splice]) -> str:
        """The text with ``splices`` made. They mustn't overlap; ones at the same place
        are made in the order given."""
        result = bytearray()
        position = 0
        for splice in sorted(splices, key=lambda splice: splice.start):
            result += self.source[position : splice.start] + splice.text.encode()
            position = splice.end
        return (result + self.source[position:]).decode()


def append_items(
    tree: Tree,
    brackets: "Node",
    items: "Sequence[Node]",
    new: Sequence[str],
    *,
    indent: str = "  ",
) -> list[Splice]:
    """Add ``new`` after the last of ``items``, the comma-separated items of ``brackets``.

    The list keeps its layout: on one line, or one item per line, with or without a comma
    after the last. Comments stay with their items. If there are no items and the brackets
    are on separate lines, the new ones go on lines of their own, after ``indent``.
    """
    children = brackets.children
    if not items and children[0].start_point[0] != children[-1].start_point[0]:
        after = children[-2].end_byte  # the opening bracket, or the last comment
        return [Splice(after, after, "".join(f"\n{indent}{item}," for item in new))]
    if not items:
        after = children[0].end_byte
        # "{}" becomes "{ x }", and "{ }" too; a comment in the braces stays after the item.
        if len(children) == 2:
            pad = " " if tree.text(children[0]) == "{" else ""
            return [Splice(after, children[-1].start_byte, pad + ", ".join(new) + pad)]
        return [Splice(after, after, f" {', '.join(new)},")]
    last = items[-1]
    index = next(i for i, child in enumerate(children) if child.id == last.id)
    following = children[index + 1 :]
    # The last one: [a,,] ends in a hole, which stays before the new item.
    comma = next((child for child in reversed(following) if child.type == ","), None)
    end = comma or last
    # Comments on the last item's line are about it, so the new item goes after them.
    for child in following:
        if child.type == "comment" and child.start_point[0] == end.end_point[0]:
            end = child
    first_line = children[0].end_point[0] != items[0].start_point[0]
    own_line = first_line and children[-1].start_point[0] != end.end_point[0]
    separator = "\n" + tree.indentation(last.start_byte) if own_line else " "
    if not own_line:
        end = comma or last
    text = ",".join(separator + item for item in new) + ("," if comma else "")
    if comma:
        return [Splice(end.end_byte, end.end_byte, text)]
    return [
        Splice(last.end_byte, last.end_byte, ","),
        Splice(end.end_byte, end.end_byte, text),
    ]
