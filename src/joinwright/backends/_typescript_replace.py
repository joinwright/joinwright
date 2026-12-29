"""Replacing a TypeScript statement or declaration with a new version (ADR-0034, ADR-0037)."""

import textwrap
from collections.abc import Sequence
from dataclasses import replace as changed
from typing import TYPE_CHECKING

from joinwright.anchors import Class
from joinwright.backends._comments import (
    Commented,
    Decision,
    Updated,
    compare,
    ends_with,
    key,
    unknown,
)
from joinwright.backends._tree_sitter import Splice, Tree
from joinwright.backends._typescript_code import (
    Body,
    Code,
    Finder,
    parse_code,
    replaced,
    replacement,
    rows,
    target_of,
)
from joinwright.backends._typescript_remove import locate
from joinwright.backends._typescript_syntax import (
    comments_between,
    declarations,
    end_of_line,
    shape,
)
from joinwright.errors import ConflictError, PlanError
from joinwright.ops._code import InsertInto

if TYPE_CHECKING:
    from tree_sitter import Node

    from joinwright.backends._typescript_code import _Item as Statement

__all__ = ["replace", "same_code", "same_thing", "update"]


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
    body, _, index = locate(tree, old)
    now = parse_code(new.code, new.path, "code", False)
    used = _names(now.body.tree, now.items[0].node)
    for following in body.items[index + 1 :]:
        if names := used & _defined(tree, following.node):
            raise ConflictError(f"it uses {min(names)}, which is defined below it")
    updated = update(tree, [old], new)
    assert updated is not None  # both are one statement (same_thing)
    if updated.decision.lost or updated.decision.regions:
        raise ConflictError("it has comments that joinwright didn't write")
    return updated.text


# --- comments (ADR-0037) ---------------------------------------------------------------

# Statements with others in them, which are left alone.
_BLOCKS = (
    "class_static_block",
    "do_statement",
    "for_in_statement",
    "for_statement",
    "if_statement",
    "labeled_statement",
    "statement_block",
    "switch_statement",
    "try_statement",
    "while_statement",
    "with_statement",
)


def same_code(old: InsertInto, new: InsertInto) -> bool:
    """Whether both have the same code, whatever their comments."""
    try:
        one, other = ([item.shape for item in _parsed(op).items] for op in (old, new))
    except PlanError:  # recorded code that was changed by hand
        return False
    return one == other


def _parsed(op: InsertInto) -> Code:
    label = f"InsertInto {op.path!r}: code"
    return parse_code(op.code, op.path, label, isinstance(target_of(op), Class))


def update(tree: Tree, known: Sequence[InsertInto], new: InsertInto) -> Updated | None:
    """The text of ``tree`` with ``new`` in the place of the old version of it (ADR-0037).

    Args:
        tree: The file.
        known: What runs recorded for it: this one first. May be empty for a declaration.
        new: One declaration, which is found by its name, or one statement, found by its old
            code.

    Returns:
        ``None`` for several statements, for a block such as an ``if``, and for a statement that
        has the same code and is there twice.
    """
    now, olds = _parsed(new), [_parsed(op) for op in known]
    if any(len(code.items) != 1 for code in (now, *olds)) or now.items[0].node.type in _BLOCKS:
        return None
    body = Finder(tree, new.path, f"InsertInto {new.path!r}").body(target_of(new))
    index = _index(body, now, olds, new)
    if index is None:
        return None
    was = olds[0] if olds else None
    there = _There(body, index)
    file, latest, *records = (there.commented, *map(_commented, (now, *olds)))
    decision = compare(file, records[0] if records else None, latest, records[1:])
    if latest.above and there.shares_above:
        in_place = ends_with(file.above, latest.above)
        decision = changed(decision, above=False, drop=0, keeps_above=not in_place)
    elif there.shares_above:
        decision = changed(decision, above=False, drop=0)
    if latest.beside and there.shares_beside:
        same = key(file.beside) == key(latest.beside)
        decision = changed(decision, beside=False, keeps_beside=not same)
    above = was.above if was is not None else ""
    beside = was.beside if was is not None else ""
    code = textwrap.dedent(new.code)
    recorded = code
    if decision.keeps_above or decision.keeps_beside:
        recorded = _joined(
            above if decision.keeps_above else now.above,
            now.items[0].text,
            beside if decision.keeps_beside else now.beside,
        )
    left = code
    if decision.same_code:
        text = _joined(above, there.without(unknown(file, [latest, *records])), beside)
        try:
            if not _commented(_parsed(changed(new, code=text))).same_comments(latest):
                left = text
        except PlanError:  # tree-sitter allows a comment before a regex's flags, but no space
            pass
    return Updated(
        decision,
        text=tree.spliced(there.splices(now, decision)),
        code=recorded,
        left=left,
        decorated=_is_decorated(there.item),
        commented=bool(file.above and file.above[-1]),
    )


def _joined(above: str, code: str, beside: str) -> str:
    return f"{above}{code} {beside}".rstrip()


def _index(body: Body, now: Code, olds: Sequence[Code], op: InsertInto) -> int | None:
    """Where the old version is: the same item as the one that ``insert_into`` replaces."""
    items, new = body.items, now.items[0]
    same = [i for i, item in enumerate(items) if item.shape == new.shape]
    if len(new.definitions) == 1:
        if same:
            return same[-1] if op.position in ("end", "after") else same[0]
        return replaced(items, now.items)
    if len(same) > 1:
        return None
    found = [i for i, item in enumerate(items) if item.shape == olds[0].items[0].shape]
    if not found:
        return None
    return found[-1] if op.position in ("end", "after") else found[0]


def _is_decorated(item: "Statement") -> bool:
    declared = item.node.child_by_field_name("declaration")  # export @one class
    nodes = [*item.nodes, *item.node.children, *(declared.children if declared else ())]
    return any(node.type == "decorator" for node in nodes)


def _lines(text: str) -> tuple[str, ...]:
    """The lines of what's above some code, without the indentation of the code."""
    lines = [line.strip() for line in text.split("\n")]
    return tuple(lines if lines[-1] else lines[:-1])


def _inside(tree: Tree, root: "Node", start: int, end: int) -> tuple[tuple[int, str], ...]:
    return tuple(
        (tree.source.count(b"\n", start, node.start_byte), tree.text(node))
        for node in comments_between(root, start, end)
    )


def _commented(code: Code) -> Commented:
    item, tree = code.items[0], code.body.tree
    return Commented(
        item.shape,
        _lines(code.above),
        tuple(item.text.split("\n")),
        _inside(tree, code.body.node, item.start, item.end),
        code.beside,
    )


class _There:
    """A declaration or statement in a file, with the comments around it."""

    def __init__(self, body: Body, index: int) -> None:
        self._body, self._index = body, index
        self.tree = tree = body.tree
        self.item = item = body.items[index]
        top = 0 if body.is_module else body.open
        if body.is_module and body.parts[0].node.type == "hash_bang_line":
            top = body.parts[0].end
        # The comments on the line of what's above belong to that.
        self.shares_above = False
        if index:
            above = body.items[index - 1]
            top = above.end
            self.shares_above = tree.same_line(top, item.start)
            if not self.shares_above:
                top = end_of_line(tree, body.parts, above.parts[-1])
        elif not body.is_module:
            self.shares_above = tree.same_line(top, item.start)
        if top and not self.shares_above:
            top = min(tree.line_end(top) + 1, item.start)
        self._top = top
        self._bottom = item.end
        following = body.items[index + 1] if index + 1 < len(body.items) else None
        if following is None or not tree.same_line(item.end, following.start):
            self._bottom = end_of_line(tree, body.parts, item.parts[-1])
        self.shares_beside = bool(tree.source[self._bottom : tree.line_end(self._bottom)].strip())
        self.commented = Commented(
            item.shape,
            _lines(self._above),
            tuple(item.text.split("\n")),
            _inside(tree, body.node, item.start, item.end),
            tree.source[item.end : self._bottom].decode().strip(),
        )

    @property
    def _above(self) -> str:
        return self.tree.source[self._top : self.item.start].decode()

    def splices(self, now: Code, decision: Decision) -> list[Splice]:
        """The edits that put ``now`` in its place, with its comments if ``decision`` says so."""
        splices = []
        if decision.above and (decision.drop or now.above):
            indent = self.tree.indentation(self.item.start)
            lines = self._above.split("\n")
            if not lines[-1].strip():
                lines.pop()
            else:  # it's on the line of the code
                lines[-1] = lines[-1].rstrip()
            kept = "".join(f"{line}\n" for line in lines[: len(lines) - decision.drop])
            new = changed(now, end=now.items[0].start).text(indent, None, start=now.start)
            text = kept + (indent + new if new else "")
            text += indent if text.endswith("\n") or not text else ""
            splices.append(Splice(self._top, self.item.start, text))
        splices.append(replacement(self._body, self._index, now))
        if decision.beside and key(now.beside) != key(self.commented.beside):
            text = f" {now.beside}" if now.beside else ""
            splices.append(Splice(self.item.end, self._bottom, text))
        return splices

    def without(self, others: Sequence[int]) -> str:
        """Its code for the manifest, without the comments that are ``others``'."""
        tree, item = self.tree, self.item
        source, indent = tree.source, tree.indentation(item.start).encode()
        cuts: list[tuple[int, int, bytes]] = []
        nodes = comments_between(self._body.node, item.start, item.end)
        for node in (nodes[index] for index in others):
            start, end = node.start_byte, node.end_byte
            line = source.rfind(b"\n", 0, start) + 1
            below = tree.line_end(end)
            opens, closes = not source[line:start].strip(), not source[end:below].strip()
            if opens and closes and line > item.start:
                cuts.append((line, below + 1, b""))
            elif closes:
                cuts.append((len(source[:start].rstrip(b" \t")), end, b""))
            else:  # code around it, which mustn't become one word
                cuts.append((start, end, b" "))
        fixed, row = (
            rows(tree.root, "string", "template_string"),
            source.count(b"\n", 0, item.start),
        )
        at = tree.line_end(item.start) + 1
        while at < item.end:
            row += 1
            if row not in fixed and source.startswith(indent, at):
                cuts.append((at, at + len(indent), b""))
            at = tree.line_end(at) + 1
        result, position = b"", item.start
        for start, end, text in sorted(cuts):
            result += source[position : max(start, position)] + (text if start >= position else b"")
            position = max(end, position)
        return (result + source[position : item.end]).decode()
