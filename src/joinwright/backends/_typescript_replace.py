"""Replacing a TypeScript statement with a new version of it (ADR-0034).

A declaration isn't handled here: its name identifies it, so it's always updated where it is.
"""

from collections import Counter
from dataclasses import replace as changed
from typing import TYPE_CHECKING

from joinwright.anchors import Class
from joinwright.backends._cutting import own_comments, split_lines
from joinwright.backends._tree_sitter import Splice, Tree
from joinwright.backends._typescript_code import parse_code, replacement, target_of
from joinwright.backends._typescript_remove import locate
from joinwright.backends._typescript_syntax import comments, declarations, read, shape
from joinwright.errors import ConflictError, PlanError
from joinwright.ops._code import InsertInto

if TYPE_CHECKING:
    from tree_sitter import Node

__all__ = ["replace", "same_thing"]


def same_thing(old: InsertInto, new: InsertInto) -> bool:
    """Whether both assign the same name, or call the same function about the same thing."""
    found = []
    for op in (old, new):
        try:
            code = parse_code(op.code, op.path, "code", isinstance(target_of(op), Class))
        except PlanError:  # recorded code that was changed by hand
            return False
        if len(code.items) != 1 or code.items[0].node.type != "expression_statement":
            return False
        found.append((code.body.tree, code.items[0].node.children[0]))
    (_, one), (_, other) = found
    if one.type != other.type:
        return False
    if one.type == "assignment_expression":
        names = [tree.text(left) for tree, left in _fields(found, "left") if left is not None]
        return names[0] == names[1] and all(
            left is not None and left.type == "identifier" for _, left in _fields(found, "left")
        )
    if one.type != "call_expression":
        return False
    for field in ("function", "type_arguments"):
        a, b = (None if n is None else shape(tree, n) for tree, n in _fields(found, field))
        if a != b:
            return False
    lists = [
        [
            shape(tree, argument)
            for argument in (node.named_children if node is not None else ())
            if argument.type != "comment"
        ]
        for tree, node in _fields(found, "arguments")
    ]
    return all(a == b for a, b in zip(*lists, strict=False))


def _fields(found: "list[tuple[Tree, Node]]", name: str) -> "list[tuple[Tree, Node | None]]":
    return [(tree, node.child_by_field_name(name)) for tree, node in found]


def _names(tree: Tree, root: "Node") -> set[str]:
    """The names that the code in ``root`` has, other than members'."""
    names, stack = set(), [root]
    while stack:
        node = stack.pop()
        if node.type in ("identifier", "shorthand_property_identifier"):
            names.add(tree.text(node))
        stack += node.children
    return names


def _defined(tree: Tree, node: "Node") -> set[str]:
    """The names that a statement gives a value when it runs, unlike a function or a type."""
    names = {d.name for d in declarations(tree, [node]) if d.what in ("variable", "class", "enum")}
    first = node.children[0] if node.children else node
    if node.type == "expression_statement" and first.type == "assignment_expression":
        left, right = (first.child_by_field_name(field) for field in ("left", "right"))
        if left is not None and right is not None and left.type == "identifier":
            names |= {tree.text(left)} - _names(tree, right)  # app = wrap(app) changes it
    return names


def replace(tree: Tree, old: InsertInto, new: InsertInto) -> str:
    """The text of ``tree`` with the statement ``new`` where ``old`` is.

    A comment that joinwright wrote with the old one goes with it, and any other stays.

    Raises:
        ConflictError: if the old one has comments in it that joinwright didn't write, or if the
            new one uses a name that's defined below it.
    """
    body, was, index = locate(tree, old)
    item, source = body.items[index], tree.source
    written = Counter(comments(was.body.tree))
    if Counter(comments(read(item.text, old.path))) - written:
        raise ConflictError("it has comments that joinwright didn't write")
    now = parse_code(new.code, new.path, "code", False)
    used = _names(now.body.tree, now.items[0].node)
    for following in body.items[index + 1 :]:
        if names := used & _defined(tree, following.node):
            raise ConflictError(f"it uses {min(names)}, which is defined below it")
    splice = replacement(body, index, changed(now, end=now.items[-1].end))
    start, end, text = splice.start, splice.end, splice.text
    # The comment at the end of the line.
    beside = source[end : tree.line_end(end)].decode().strip()
    own = was.body.tree.source[was.items[-1].end : was.end].decode().strip()
    if beside in ("", own):
        remark = now.body.tree.source[now.items[-1].end : now.end].decode().strip()
        end, text = tree.line_end(end) if beside else end, f"{text} {remark}" if remark else text
    # And those above.
    above = was.body.tree.source[: was.items[0].start].decode().splitlines()
    lines, row = split_lines(source.decode()), source.count(b"\n", 0, start)
    top = own_comments(lines, row, above)
    if row - top == len(above) and tree.starts_line(start):
        indent = tree.indentation(start)
        lead = now.body.tree.source[: now.items[0].start].decode().splitlines()
        start = len("".join(lines[:top]).encode())
        text = "".join(f"{indent}{line}\n" for line in lead) + indent + text
    return tree.spliced([Splice(start, end, text)])
