"""Whether a TypeScript file still uses what an edit that's gone from it defined (ADR-0032)."""

import re
from typing import TYPE_CHECKING

from joinwright._plan import Operation
from joinwright.anchors import Class
from joinwright.backends._tree_sitter import Tree
from joinwright.backends._typescript_code import Finder, parse_code, target_of
from joinwright.backends._typescript_imports import imported_names, wanted_names
from joinwright.backends._typescript_syntax import declarations, is_binding
from joinwright.errors import AnchorError
from joinwright.ops._code import InsertInto
from joinwright.ops._imports import AddImport

if TYPE_CHECKING:
    from tree_sitter import Node

__all__ = ["still_uses"]

_NAMES = ("identifier", "type_identifier", "shorthand_property_identifier")


def still_uses(tree: Tree, op: Operation) -> str | None:
    """A name that ``op`` defined and that ``tree``, the file without the edit, still uses.

    As in Python, what a function defines is only looked for in there, and a member of a class
    wherever something has a member of that name.
    """
    if isinstance(op, AddImport):
        wanted = [name.local for name in wanted_names(op)]
        return _used(tree, tree.root, wanted)
    if not isinstance(op, InsertInto):
        return None
    target = target_of(op)
    code = parse_code(op.code, op.path, f"InsertInto {op.path!r}: code", isinstance(target, Class))
    if isinstance(target, Class):
        wanted = [d.name for item in code.items for d in item.definitions]
        return _used(tree, tree.root, wanted, members=True)
    new = code.body.tree
    wanted = [declared.name for declared in declarations(new, new.root.named_children)]
    wanted += [name.local for name in imported_names(new)]
    try:
        body = Finder(tree, op.path, "").body(target).node
    except AnchorError:  # what it was in is gone too
        return None
    return _used(tree, body, wanted)


def _used(tree: Tree, root: "Node", wanted: list[str], *, members: bool = False) -> str | None:
    """The first of ``wanted`` that anything in ``root`` but its imports uses, or with
    ``members``, that's a member of something, as in ``this.name``."""
    used: set[str] = set()
    stack = [root] if wanted else []
    while stack:
        node = stack.pop()
        if node.type == "import_statement":
            continue
        if members:
            if node.type == "member_expression" and (name := node.child_by_field_name("property")):
                used.add(tree.text(name))
        elif node.type in _NAMES and not is_binding(node):
            used.add(tree.text(node))
        elif node.type.startswith("jsx_"):  # what JSX is compiled to may need it
            used.add("React")
        elif node.type == "comment":
            used.update(re.findall(r"@jsx\w*\s+([\w$]+)", tree.text(node)))
        stack.extend(node.children)
    return next((name for name in wanted if name in used), None)
