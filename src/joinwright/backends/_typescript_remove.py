"""Removing what an edit put in a TypeScript file (ADR-0032).

As in Python, the text is cut, and the result is compared with what it should mean.
"""

import re
from collections import Counter
from collections.abc import Sequence
from typing import TYPE_CHECKING

from joinwright._plan import Operation
from joinwright.anchors import Class
from joinwright.backends._cutting import cut_item, cut_lines, cut_only, own_comments, split_lines
from joinwright.backends._tree_sitter import Tree
from joinwright.backends._typescript_code import (
    Finder,
    defined,
    parse_code,
    parse_value,
    spaced,
    target_of,
)
from joinwright.backends._typescript_imports import (
    Import,
    imports_of,
    specifiers,
    wanted_names,
)
from joinwright.backends._typescript_syntax import comments, end_of_line, parts, read, shape
from joinwright.errors import ConflictError
from joinwright.ops._code import AppendToList, InsertInto
from joinwright.ops._imports import AddImport

if TYPE_CHECKING:
    from tree_sitter import Node

__all__ = ["remove"]

_SHARED = "it shares a line with other code"
_QUIRK = "joinwright can't remove it without changing the code around it"


def remove(tree: Tree, op: Operation) -> str:
    """Return the text of ``tree`` without what ``op``, which is there as it was made, put there.

    Raises:
        ConflictError: with the reason, if it has to stay.
    """
    match op:
        case AddImport():
            return _remove_import(tree, op)
        case InsertInto():
            return _remove_code(tree, op)
        case _:
            assert isinstance(op, AppendToList)
            return _remove_element(tree, op)


def _checked(
    tree: Tree, result: str, path: str, size: int, *, own: Sequence[str] = (), end: int = 0
) -> str:
    """``result``, if it's ``tree`` without one piece whose shape has ``size`` tokens.

    Only comments in ``own``, or on the line of ``end``, the end of the piece, may be gone.

    Raises:
        ConflictError: if it isn't.
    """
    after = read(result, path)
    old, new = shape(tree, tree.root), shape(after, after.root)
    if not after.root.children:  # an empty file has a shape of its own
        new = [old[0], old[-1]]
    same = 0
    while same < len(new) and same < len(old) and old[same] == new[same]:
        same += 1
    if after.root.has_error or len(old) - len(new) != size or old[same + size :] != new[same:]:
        raise ConflictError(_QUIRK)
    line = tree.source[end : tree.line_end(end)].decode()
    lost = Counter(comments(tree)) - Counter(comments(after)) - Counter(own)
    if any(comment not in line for comment in lost):
        raise ConflictError("it has comments that joinwright didn't write")
    return result


def _span(tree: Tree, node: "Node") -> tuple[int, int]:
    """Where ``node`` starts and ends, in characters."""
    start = len(tree.source[: node.start_byte].decode())
    return start, start + len(tree.text(node))


def _without_lines(
    tree: Tree, start: int, end: int, *, first: bool, apart: bool, above: Sequence[str] = ()
) -> str:
    """The text without the lines from ``start`` to ``end``, which are byte offsets.

    Raises:
        ConflictError: if there's something else on them.
    """
    if not tree.starts_line(start) or tree.source[end : tree.line_end(end)].strip():
        raise ConflictError(_SHARED)
    lines = split_lines(tree.source.decode())
    top = own_comments(lines, tree.source.count(b"\n", 0, start), above)
    bottom = tree.source.count(b"\n", 0, end) + 1
    return "".join(cut_lines(lines, top, bottom, first=first, spaced=apart))


# --- imports ---------------------------------------------------------------------------


def _remove_import(tree: Tree, op: AddImport) -> str:
    wanted = wanted_names(op)
    if not wanted:  # it only runs the module
        statement = next(
            i for i in imports_of(tree) if i.module == op.module_name and i.clause is None
        )
        return _remove_statement(tree, op, statement)
    (name,) = wanted
    _check_unused(tree, name.local, op.path)
    statement = next(i for i in imports_of(tree) if any(n.local == name.local for n in i.names))
    if len(statement.names) == 1:
        return _remove_statement(tree, op, statement)
    clause, braces = statement.clause, statement.braces
    assert clause is not None
    text = tree.source.decode()
    named = specifiers(braces) if braces is not None else []
    index = [n.local for n in statement.names].index(name.local) - statement.has_default
    if index < 0:  # import Default, { ... }
        start = _span(tree, clause.children[0])[0]
        end = _span(tree, clause.children[2])[0]
        return _checked(tree, text[:start] + text[end:], op.path, 2)
    if len(named) > 1:
        node = named[index]
        result = cut_item(text, [_span(tree, item) for item in named], index, comment="//")
        size = len(shape(tree, node)) + 1
        return _checked(tree, result, op.path, size, end=node.end_byte)
    start, end = _span(tree, clause.children[0])[1], _span(tree, clause)[1]
    size = len(shape(tree, clause.children[2])) + 1
    return _checked(tree, text[:start] + text[end:], op.path, size)


def _remove_statement(tree: Tree, op: AddImport, statement: Import) -> str:
    among = parts(tree, tree.root)
    part = next(part for part in among if part.node.id == statement.node.id)
    result = _without_lines(
        tree, part.start, end_of_line(tree, among, part), first=False, apart=False
    )
    return _checked(tree, result, op.path, len(shape(tree, part.node)), end=part.end)


_NAMES = ("identifier", "type_identifier", "shorthand_property_identifier")


def _check_unused(tree: Tree, name: str, path: str) -> None:
    """Check that nothing in the file but its imports has ``name``.

    Raises:
        ConflictError: if something does.
    """
    stack = [tree.root]
    while stack:
        node = stack.pop()
        if node.type == "import_statement":
            continue
        used = node.type in _NAMES and tree.text(node) == name
        # What JSX is compiled to may need it.
        used |= name == "React" and node.type.startswith("jsx_")
        used |= node.type == "comment" and bool(
            re.search(rf"@jsx\w*\s+{re.escape(name)}\b", tree.text(node))
        )
        if used:
            raise ConflictError(f"{path} uses {name}")
        stack.extend(node.children)


# --- statements and class members ------------------------------------------------------


def _remove_code(tree: Tree, op: InsertInto) -> str:
    label = f"InsertInto {op.path!r}"
    target = target_of(op)
    body = Finder(tree, op.path, label).body(target)
    code = parse_code(op.code, op.path, f"{label}: code", isinstance(target, Class))
    items, new = body.items, code.items
    starts = [
        i
        for i in range(len(items) - len(new) + 1)
        if all(a.shape == b.shape for a, b in zip(items[i:], new, strict=False))
    ]
    first = starts[-1] if op.position in ("end", "after") else starts[0]
    last = first + len(new) - 1
    found = items[first : last + 1]
    size = sum(len(item.shape) for item in found)
    own = comments(code.body.tree)
    end = end_of_line(tree, body.parts, found[-1].parts[-1])
    apart = [part for item in found for part in item.parts]
    others = [p for p in body.parts if p not in apart and not found[0].start < p.start < end]
    if not body.is_module and not others:
        # It's all there is in the braces.
        result = (tree.source[: body.open] + tree.source[body.close :]).decode()
        return _checked(tree, result, op.path, size, own=own, end=found[-1].end)
    previous = items[first - 1] if first else None
    following = items[last + 1] if last + 1 < len(items) else None
    result = _without_lines(
        tree,
        found[0].start,
        end,
        first=not body.is_module and first == 0,
        apart=bool(
            (previous and spaced(previous, found[0]))
            or (following and spaced(found[-1], following))
        )
        and not (previous and following and spaced(previous, following)),
        above=code.body.tree.source[code.start : code.items[0].start].decode().splitlines(),
    )
    return _checked(tree, result, op.path, size, own=own, end=found[-1].end)


# --- lists -----------------------------------------------------------------------------


def _remove_element(tree: Tree, op: AppendToList) -> str:
    label = f"AppendToList {op.path!r}"
    finder = Finder(tree, op.path, label)
    body = finder.body(op.anchor.within)
    array = defined(body.items[finder.find(op.anchor, body)], op.anchor).value
    assert array is not None  # apply() has found the element in it
    code = parse_value(op.value, op.path, f"{label}: value")
    wanted = shape(code.body.tree, code.body.node)
    elements = [node for node in array.named_children if node.type != "comment"]
    index = max(i for i, node in enumerate(elements) if shape(tree, node) == wanted)
    text, spans = tree.source.decode(), [_span(tree, node) for node in elements]
    if len(spans) > 1:
        result = cut_item(text, spans, index, comment="//")
    else:
        result = cut_only(text, spans[0], comment="//")
    size = len(wanted) + (len(spans) > 1)
    own = comments(code.body.tree)
    return _checked(tree, result, op.path, size, own=own, end=elements[index].end_byte)
