"""Anchors, InsertInto and AppendToList for the TypeScript backend (ADR-0027).

What anchors mean in TypeScript:

- ``Module()``: the file. Its "start" is after the directives and imports at the top.
- ``Class(name)``: a ``class``, also ``abstract``, directly in the module or ``within`` body.
- ``Function(name)``: a ``function``, a method, getter, setter or ``constructor``, or a
  variable or class field that holds a function (``const f = () => { ... }``). Overloads are
  one function with their implementation.
- ``Variable(name)``: a ``const``, ``let`` or ``var``, or a class field. One that holds a
  function or class is found by that anchor as well.
- ``Statement(code)``: a statement, or a member of the class it's ``within``, equal to ``code``
  in everything but comments and formatting. One of several on a line stands for the line.

``export``, ``declare``, ``async``, ``static`` and decorators make no difference. Interfaces,
enums, types and namespaces have no anchor.

"start" of a body is after its directives (``"use server"``). Only a body in braces has a
"start" and an "end": ``const f = () => 1`` doesn't.
"""

import re
import textwrap
from collections.abc import Iterator
from dataclasses import dataclass, replace
from functools import cached_property
from typing import TYPE_CHECKING

from joinwright.anchors import Class, Function, Module, Statement, Variable
from joinwright.backends._anchors import KINDS, already_defined, no_single_match
from joinwright.backends._tree_sitter import Splice, Tree, append_items
from joinwright.backends._typescript_imports import (
    clash,
    imported_names,
    is_pinned,
    top_of_file,
)
from joinwright.backends._typescript_syntax import (
    VALUE,
    declarations,
    find_child,
    read,
    shape,
    shows_semicolons,
)
from joinwright.errors import AnchorError, ConflictError, PlanError
from joinwright.ops.code import AppendToList, InsertInto

if TYPE_CHECKING:
    from tree_sitter import Node

__all__ = ["append_to_list", "identity", "insert_into"]


# --- statements and class members ------------------------------------------------------

_FUNCTIONS = ("arrow_function", "function_expression", "generator_function")
_METHODS = ("method_definition", "method_signature", "abstract_method_signature")
_SIGNATURES = ("function_signature", *_METHODS[1:])
_TRIVIA = ("comment", "hash_bang_line")


@dataclass(frozen=True)
class _Definition:
    """Something an item defines, that an anchor can name."""

    name: str
    what: str  # "function", "getter", "interface", ...
    kinds: tuple[str, ...]  # of the anchors that find it, or what it is if none does
    node: "Node"  # the declaration, or the function or class a variable holds
    value: "Node | None" = None  # what a variable or field is set to
    static: bool = False

    def describe(self) -> str:
        """E.g. ``"static function 'load'"``."""
        return f"{'static ' if self.static else ''}{self.what} {self.name!r}"


@dataclass(frozen=True)
class _Item:
    """A statement of a body or a member of a class, with its decorators and semicolon."""

    tree: Tree
    nodes: "tuple[Node, ...]"
    end: int

    @property
    def start(self) -> int:
        return self.nodes[0].start_byte

    @property
    def node(self) -> "Node":
        """The statement or member itself; of overloads, the last."""
        return self.nodes[-1]

    @property
    def text(self) -> str:
        return self.tree.source[self.start : self.end].decode()

    @cached_property
    def shape(self) -> list[tuple[str, str]]:
        return [token for node in self.nodes for token in shape(self.tree, node)]

    @cached_property
    def definitions(self) -> list[_Definition]:
        return list(_definitions(self.tree, self.node))

    @cached_property
    def takes(self) -> dict[tuple[str, str], str]:
        """What no other item of its body can have too, and the name to give for it.

        That's each of its names with one of its meanings: TypeScript rejects ``const a`` next
        to ``function a``, but not next to ``type a``, nor a getter next to its setter.
        """
        parent = self.node.parent
        if parent is not None and parent.type == "class_body":
            return {
                (f"{'static ' if d.static else ''}{d.name}", accessor): d.name
                for d in self.definitions
                for accessor in ("getter", "setter")
                if d.what == accessor or d.what not in ("getter", "setter")
            }
        taken = {
            (declared.name, meaning): declared.name
            for declared in declarations(self.tree, [self.node])
            if declared.what != "namespace"  # it can add to something else of its name
            for meaning in declared.meanings
        }
        if find_child(self.node, "default") and not find_child(self.node, "interface_declaration"):
            taken["export default", VALUE] = "export default"
        return taken


def _items(tree: Tree, body: "Node") -> list[_Item]:
    """The statements or members directly in ``body``."""
    items: list[_Item] = []
    decorators: list[Node] = []
    for node in body.children:
        if node.type in _TRIVIA or node.type in ("{", "}"):
            continue
        if node.type in (";", "empty_statement"):
            if items:
                items[-1] = replace(items[-1], end=node.end_byte)
        elif node.type == "decorator":
            decorators.append(node)
        else:
            item = _Item(tree, (*decorators, node), _code_end(node))
            if items and _is_overload(items[-1], item):
                item = replace(item, nodes=(*items[-1].nodes, *item.nodes))
                items.pop()
            items.append(item)
            decorators = []
    return items


def _code_end(node: "Node") -> int:
    """The end of ``node``, not counting a comment after it.

    The parser puts a comment on the line of a statement without a semicolon inside it.
    """
    end = node
    while end.children:
        end = next(child for child in reversed(end.children) if child.type != "comment")
    return end.end_byte


def _is_overload(signature: _Item, item: _Item) -> bool:
    """Whether ``item`` is another overload of ``signature``, or their implementation."""
    if not (signature.definitions and item.definitions):
        return False
    one, other = signature.definitions[0], item.definitions[0]
    return one.node.type in _SIGNATURES and (
        one.name,
        one.what,
        one.static,
    ) == (other.name, other.what, other.static)


def _definitions(tree: Tree, node: "Node") -> Iterator[_Definition]:
    """What a statement or class member defines."""
    name = node.child_by_field_name("name")
    if node.type in (*_METHODS, "public_field_definition"):
        if name is not None and name.type != "computed_property_name":
            text = tree.text(name)[1:-1] if name.type == "string" else tree.text(name)
            what = "function"
            for word, accessor in (("get", "getter"), ("set", "setter")):
                if find_child(node, word) is not None:
                    what = accessor
            yield _definition(node, text, what, static=find_child(node, "static") is not None)
        return
    for declared in declarations(tree, [node]):
        name = declared.node.child_by_field_name("name")
        if name is None or not name.type.endswith("_pattern"):  # not const { a } = ...
            yield _definition(declared.node, declared.name, declared.what)


def _definition(node: "Node", name: str, what: str, static: bool = False) -> _Definition:
    if node.type not in ("variable_declarator", "public_field_definition"):
        kind = "function" if what in ("getter", "setter") else what
        return _Definition(name, what, (kind,), node, static=static)
    value = _bare(node.child_by_field_name("value"))
    if value is not None and value.type in (*_FUNCTIONS, "class"):
        what = "class" if value.type == "class" else "function"
        return _Definition(name, what, (what, "variable"), value, value, static)
    return _Definition(name, "variable", ("variable",), node, value, static)


def _bare(value: "Node | None") -> "Node | None":
    """``value`` without the parentheses and types around it: ``[1]`` for ``[1] as const``."""
    while value is not None and value.type in (
        "parenthesized_expression",
        "as_expression",
        "satisfies_expression",
        "type_assertion",
    ):
        inner = [node for node in value.named_children if node.type != "comment"]
        value = inner[-1] if value.type == "type_assertion" else inner[0]
    return value


# --- finding anchors -------------------------------------------------------------------


@dataclass(frozen=True)
class _Body:
    """Where statements or class members are: the file, or a block or class in braces."""

    tree: Tree
    node: "Node"

    @cached_property
    def items(self) -> list[_Item]:
        return _items(self.tree, self.node)

    @cached_property
    def children(self) -> "list[Node]":
        """What's in the body, comments too, with the braces."""
        children = self.node.children
        while not self.is_module and children[-1].type == "comment":
            children = children[:-1]  # after the brace: see _code_end
        return children

    @property
    def is_module(self) -> bool:
        return self.node.type == "program"


@dataclass(frozen=True)
class _Finder:
    tree: Tree
    path: str
    op: str  # e.g. "InsertInto 'src/app.ts'", for messages

    def body(self, anchor: Module | Class | Function | None) -> _Body:
        """The body that ``anchor`` names; the module for ``None``.

        Raises:
            AnchorError: if ``anchor`` isn't there, or has no body in braces.
        """
        if anchor is None or isinstance(anchor, Module):
            return _Body(self.tree, self.tree.root)
        parent = self.body(anchor.within)
        item = parent.items[self.find(anchor, parent)]
        node = _defined(item, anchor).node.child_by_field_name("body")
        if node is None or node.type not in ("statement_block", "class_body"):
            raise AnchorError(f"{self.op}: {anchor.describe()} has no body in braces")
        return _Body(self.tree, node)

    def find(self, anchor: Class | Function | Variable | Statement, body: _Body) -> int:
        """The index of the one item of ``body`` matching ``anchor``."""
        items = body.items
        if isinstance(anchor, Statement):
            code = _parse_code(
                anchor.code,
                self.path,
                f"{self.op}: Statement code",
                isinstance(anchor.within, Class),
            )
            if len(code.items) != 1:
                raise PlanError(
                    f"{self.op}: Statement anchor must be one statement, not {len(code.items)}:"
                    f" {anchor.code!r}"
                )
            matches = [i for i, item in enumerate(items) if item.shape == code.items[0].shape]
        else:
            kind = KINDS[type(anchor)]
            matches = [
                i
                for i, item in enumerate(items)
                if any(d.name == anchor.name and kind in d.kinds for d in item.definitions)
            ]
        if len(matches) == 1:
            return matches[0]
        names: dict[str, list[str]] = {}
        for item in items:
            for definition in item.definitions:
                for kind in definition.kinds:
                    names.setdefault(kind, []).append(definition.name)
        lines = [items[i].node.start_point[0] + 1 for i in matches]
        code_lines = [_first_line(item.text) for item in items]
        raise no_single_match(self.op, anchor, lines, names, code_lines)


def _first_line(text: str) -> str:
    first, *rest = text.splitlines()
    return f"{first} ..." if rest else first


def _defined(item: _Item, anchor: Class | Function | Variable) -> _Definition:
    kind = KINDS[type(anchor)]
    return next(d for d in item.definitions if d.name == anchor.name and kind in d.kinds)


# --- code from a plan ------------------------------------------------------------------

_IN_CLASS = "class _ {\n"


@dataclass(frozen=True)
class _Code:
    """Code to insert: statements, or class members, which only parse inside a class."""

    body: _Body
    start: int
    end: int

    @property
    def items(self) -> list[_Item]:
        return self.body.items

    def text(self, indent: str, unit: str | None, *, start: int, semicolon: bool = False) -> str:
        """The code from ``start``, with ``indent`` before every line but the first.

        Its own levels of indentation become ``unit`` s, if there is one. Lines that start
        inside a string stay as they are, since their spaces are part of it.
        ``semicolon`` adds one to the last statement.
        """
        tree, source, end = self.body.tree, self.body.tree.source, self.end
        if semicolon:
            last = self.items[-1].end
            source, end = source[:last] + b";" + source[last:], end + 1
        own = _unit(tree, self.body.node)
        fixed = _rows(tree.root, "string", "template_string")
        first, *rest = source[start:end].decode().split("\n")
        lines = [first]
        for row, line in enumerate(rest, source.count(b"\n", 0, start) + 1):
            code = line.lstrip(" \t")
            if row in fixed or not code:
                lines.append(line)
                continue
            lead, levels = line.removesuffix(code), 0
            while own and unit and lead.startswith(own):
                lead, levels = lead.removeprefix(own), levels + 1
            lines.append(indent + (unit or "") * levels + lead + code)
        return "\n".join(lines)


def _rows(root: "Node", *types: str) -> set[int]:
    """The rows, from 0, that start inside a node of one of ``types``."""
    rows: set[int] = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type in types and node.is_named:
            rows.update(range(node.start_point[0] + 1, node.end_point[0] + 1))
        else:
            stack.extend(node.children)
    return rows


def _parse_code(code: str, path: str, what: str, in_class: bool) -> _Code:
    """Parse statements, or class members if ``in_class``."""
    text = textwrap.dedent(code).strip("\n").rstrip()
    before, after = (_IN_CLASS, "\n}") if in_class else ("", "")
    tree = read(before + text + after, path)
    root = tree.root
    problem = tree.problem()
    if problem is None and in_class and len(root.named_children) != 1:
        problem = (2, 1)  # code that closes the class
    if problem is not None:
        line, column = problem
        where = " in a class" if in_class else ""
        raise PlanError(
            f"{what} isn't valid TypeScript{where}:"
            f" line {line - before.count(chr(10))}, column {column}"
        )
    node = root.named_children[0].child_by_field_name("body") if in_class else root
    assert node is not None
    body = _Body(tree, node)
    if not body.items:
        raise PlanError(f"{what} has no statements, only comments: {code!r}")
    return _Code(body, len(before), len(tree.source) - len(after))


# --- InsertInto ------------------------------------------------------------------------


def insert_into(tree: Tree, op: InsertInto) -> list[Splice]:
    """The edits that insert ``op.code``; none if it's already there."""
    label = f"InsertInto {op.path!r}"
    finder = _Finder(tree, op.path, label)
    target = _target(op)
    body = finder.body(target)
    code = _parse_code(op.code, op.path, f"{label}: code", isinstance(target, Class))
    items, new = body.items, code.items
    if any(
        all(a.shape == b.shape for a, b in zip(items[i:], new, strict=False))
        for i in range(len(items) - len(new) + 1)
    ):
        return []
    taken = {key: i for i, item in enumerate(items) for key in item.takes}
    clashes = {taken[key]: name for item in new for key, name in item.takes.items() if key in taken}
    if clashes:
        index, name = next(iter(clashes.items()))
        # Replace it if it's the same thing: not one of several names, or half of one.
        if not (op.replace and len(new) == len(clashes) == 1 and _replaces(items[index], new[0])):
            raise already_defined(op, target.describe(), name)
        return [_replacement(body, index, code)]
    if body.is_module:
        _check_imported(tree, op, code)
    if op.position == "start":
        index = _start(body)
    elif op.position == "end":
        index = len(items)
    else:
        assert isinstance(op.anchor, (Class, Function, Variable, Statement))
        index = finder.find(op.anchor, body) + (op.position == "after")
    return _inserted(body, index, code, above=op.position in ("start", "before"))


def _target(op: InsertInto) -> Module | Class | Function:
    """The anchor whose body the code goes into."""
    if op.position in ("start", "end"):
        assert isinstance(op.anchor, (Module, Class, Function))
        return op.anchor
    assert isinstance(op.anchor, (Class, Function, Variable, Statement))
    return op.anchor.within or Module()


def identity(op: InsertInto) -> str | None:
    """E.g. ``"function 'load'"``, if ``op`` inserts one declaration of one name."""
    in_class = isinstance(_target(op), Class)
    code = _parse_code(op.code, op.path, f"InsertInto {op.path!r}: code", in_class)
    if len(code.items) != 1 or len(code.items[0].definitions) != 1:
        return None
    return code.items[0].definitions[0].describe()


def _replaces(old: _Item, new: _Item) -> bool:
    return len(new.definitions) == 1 and [d.name for d in old.definitions] == [
        new.definitions[0].name
    ]


def _check_imported(tree: Tree, op: InsertInto, code: _Code) -> None:
    """Check that the file doesn't import a name that ``code`` declares.

    Raises:
        ConflictError: if it does, with the same meaning.
    """
    names = imported_names(tree)
    for declared in declarations(code.body.tree, [item.node for item in code.items]):
        for name in names:
            if clash(name, declared):
                raise ConflictError(
                    f"InsertInto {op.path!r}: the file already imports {name.local!r}, from"
                    f" {name.module!r}, so it can't declare another",
                    hint=f"Rename or remove the import in {op.path} and run again.",
                )


def _start(body: _Body) -> int:
    """The index after the directives, and in a file the imports, that ``body`` starts with."""
    if body.is_module:
        return len(top_of_file(body.tree))
    return next(
        (i for i, item in enumerate(body.items) if not _is_directive(item)), len(body.items)
    )


def _is_directive(item: _Item) -> bool:
    return item.node.type == "expression_statement" and item.node.children[0].type == "string"


def _replacement(body: _Body, index: int, code: _Code) -> Splice:
    """Put ``code`` in the place of an item, whose comments stay."""
    item = body.items[index]
    following = body.items[index + 1] if index + 1 < len(body.items) else None
    text = code.text(
        body.tree.indentation(item.start),
        _unit(body.tree, body.tree.root),
        start=code.items[0].start,
        semicolon=following is not None and _runs_on(code.items[-1], following),
    )
    return Splice(item.start, item.end, text)


def _inserted(body: _Body, index: int, code: _Code, *, above: bool) -> list[Splice]:
    """Insert ``code`` before the item at ``index``, on lines of its own.

    It sits directly below the item before it, or if ``above``, directly above the one after
    it, whose comments stay with it. Definitions get a blank line on each side.
    """
    tree, items = body.tree, body.items
    # Several items on a line stay together.
    while 0 < index < len(items) and tree.same_line(items[index - 1].end, items[index].start):
        index += -1 if above else 1
    previous = items[index - 1] if index else None
    following = items[index] if index < len(items) else None
    base, indent = _indentation(body)
    text = code.text(
        indent,
        _unit(tree, tree.root),
        start=code.start,
        semicolon=following is not None and _runs_on(code.items[-1], following),
    )
    gap = previous is not None and _spaced(previous, code.items[0])
    gap_after = following is not None and _spaced(code.items[-1], following)
    splices = []
    if previous is not None and _runs_on(previous, code.items[0]):
        splices.append(Splice(previous.end, previous.end, ";"))
    if following is not None and (above or previous is None):
        return splices + _inserted_above(body, previous, following, text, gap, gap_after)
    if previous is not None:
        end = _end_of_line(body, previous)
    elif body.is_module:  # nothing but comments
        end = len(tree.source.rstrip())
        return [Splice(end, len(tree.source), ("\n\n" if end else "") + text + "\n")]
    else:
        end = body.children[-2].end_byte  # the {, or the last comment
    before = "\n\n" if gap else "\n"
    close = None if body.is_module else body.children[-1].start_byte
    if (
        close is not None
        and not tree.source[end:close].strip()
        and (previous is None or tree.same_line(end, close))
    ):
        first = body.children[1]
        if previous is not None and tree.same_line(body.node.start_byte, close):  # { a(); }
            splices.append(Splice(body.node.start_byte + 1, first.start_byte, f"\n{indent}"))
        return [*splices, Splice(end, close, f"{before}{indent}{text}\n{base}")]
    after = "\n" if gap_after and not _BLANK_BELOW.match(tree.source, end) else ""
    return [*splices, Splice(end, end, f"{before}{indent}{text}{after}")]


_BLANK_ABOVE = re.compile(rb"(?:\A|\n)[ \t]*\n\Z")
_BLANK_BELOW = re.compile(rb"[ \t]*\n[ \t]*(?:\n|\Z)")


def _inserted_above(
    body: _Body, previous: _Item | None, following: _Item, text: str, gap: bool, gap_after: bool
) -> list[Splice]:
    tree = body.tree
    base, indent = _indentation(body)
    start = _start_with_comments(body, previous, following)
    below = "\n\n" if gap_after else "\n"
    line = tree.source.rfind(b"\n", 0, start) + 1
    if not tree.source[line:start].strip():
        above = tree.source[:line]
        if previous is None:  # comments that stay on top of the file
            gap = body.is_module and bool(above)
        blank = "\n" if gap and not _BLANK_ABOVE.search(above) else ""
        return [Splice(line, line, f"{blank}{indent}{text}{below}")]
    # { a(); }: each part gets a line
    space = len(tree.source[:start].rstrip(b" \t"))
    splices = [Splice(space, start, f"\n{indent}{text}{below}{indent}")]
    if not body.is_module:
        end, close = body.children[-2].end_byte, body.children[-1].start_byte
        if tree.same_line(end, close):
            splices.append(Splice(end, close, f"\n{base}"))
    return splices


def _start_with_comments(body: _Body, previous: _Item | None, following: _Item) -> int:
    """Where ``following`` starts, with the comments directly above it."""
    start = following.nodes[0]
    line: int | None = None  # a comment on this one is about what comes before
    if previous is not None:
        line = previous.node.end_point[0]
    elif not body.is_module:
        line = body.node.start_point[0]
    children = body.children
    for node in reversed(children[: children.index(start)]):
        if (
            node.type != "comment"
            or start.start_point[0] - node.end_point[0] > 1
            or (node.start_point[0] == line != start.start_point[0])
            or (body.is_module and is_pinned(body.tree, node))
        ):
            break
        start = node
    return start.start_byte


def _end_of_line(body: _Body, item: _Item) -> int:
    """The end of ``item``, or of the comments after it on its line."""
    end = max(item.end, item.node.end_byte)
    for node in body.children:
        if node.type == "comment" and node.start_byte >= end:
            if not body.tree.same_line(end, node.start_byte):
                break
            end = node.end_byte
    return end


def _runs_on(item: _Item, following: _Item) -> bool:
    """Whether ``following`` would be read as more of ``item``, which has no semicolon."""
    text = item.text
    if text.endswith(";"):
        return False
    is_block = item.node.type in ("method_definition", "class_static_block")
    # The parser reads export default function () {} as an expression, which can go on.
    value = item.node.child_by_field_name("value")
    if text.endswith("}") and (is_block or (value is None and not shows_semicolons(item.node))):
        return False
    return re.match(r"[(\[{`+\-*/<]|in(?:stanceof)?\b", following.text) is not None


def _spaced(one: _Item, other: _Item) -> bool:
    """Whether there's a blank line between two items."""
    if _is_directive(one) != _is_directive(other):
        return True
    imports = [item.node.type == "import_statement" for item in (one, other)]
    return imports[0] != imports[1] or _is_block(one) or _is_block(other)


def _is_block(item: _Item) -> bool:
    """Whether ``item`` defines something with a body. A function in a variable or field
    counts if it's on several lines."""
    return any(
        d.node.child_by_field_name("body") is not None
        and (d.value is None or d.node.start_point[0] != d.node.end_point[0])
        for d in item.definitions
    )


# --- indentation -----------------------------------------------------------------------


def _indentation(body: _Body) -> tuple[str, str]:
    """The indentation of the closing brace of ``body``, and of what's in it."""
    if body.is_module:
        return "", ""
    tree = body.tree
    opening, *inside, closing = body.children
    base = tree.indentation(closing.start_byte if tree.starts_line(closing) else opening.start_byte)
    for node in inside:
        if tree.starts_line(node):
            return base, tree.indentation(node.start_byte)
    return base, base + (_unit(tree, tree.root) or "  ")


def _unit(tree: Tree, root: "Node") -> str | None:
    """What ``root`` is indented with, by the first brackets in it whose contents are."""
    stack = [root]
    while stack:
        node = stack.pop()
        if len(node.children) > 2 and node.children[0].type in ("{", "[", "("):
            outer, inner = (tree.indentation(n.start_byte) for n in node.children[:2])
            if tree.starts_line(node.children[1]) and inner.startswith(outer) and inner != outer:
                return inner.removeprefix(outer)
        stack.extend(reversed(node.children))
    return None


# --- AppendToList ----------------------------------------------------------------------


def append_to_list(tree: Tree, op: AppendToList) -> list[Splice]:
    """The edits that append ``op.value`` to the array; none if it's already there."""
    label = f"AppendToList {op.path!r}"
    finder = _Finder(tree, op.path, label)
    body = finder.body(op.anchor.within)
    array = _defined(body.items[finder.find(op.anchor, body)], op.anchor).value
    if array is None or array.type != "array":
        found = "no value" if array is None else f"a value of type {array.type}"
        raise AnchorError(f"{label}: {op.anchor.describe()} has {found}, not an array literal")
    code = _parse_value(op.value, op.path, f"{label}: value")
    value = code.body.node
    elements = [node for node in array.named_children if node.type != "comment"]
    if any(shape(tree, node) == shape(code.body.tree, value) for node in elements):
        return []
    unit = _unit(tree, tree.root)
    comments = [node for node in array.named_children if tree.starts_line(node)]
    if elements:
        indent = tree.indentation(elements[-1].start_byte)
    elif comments:
        indent = tree.indentation(comments[-1].start_byte)
    else:
        indent = tree.indentation(array.start_byte)
        if array.start_point[0] != array.end_point[0]:
            indent += unit or "  "
    text = code.text(indent, unit, start=code.start)
    return append_items(tree, array, elements, [text], indent=indent)


def _parse_value(code: str, path: str, what: str) -> _Code:
    """Parse an expression, as an element of an array."""
    tree = read(f"[\n{textwrap.dedent(code).strip()}\n]", path)
    node = tree.root
    # Only an array with one element is one expression; "a] + [b" isn't.
    for kind in ("expression_statement", "array", None):
        inner = [n for n in node.children if n.type not in ("[", "]", "comment")]
        if tree.root.has_error or len(inner) != 1 or kind not in (inner[0].type, None):
            raise PlanError(f"{what} isn't a valid TypeScript expression: {code!r}")
        node = inner[0]
    if node.type == "spread_element" or not node.is_named:
        raise PlanError(f"{what} isn't a valid TypeScript expression: {code!r}")
    return _Code(_Body(tree, node), node.start_byte, node.end_byte)
