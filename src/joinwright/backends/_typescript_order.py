"""What the statements of a TypeScript file define and need, to put them in order (ADR-0034).

As in Python, but functions and types are there from the start, so nothing has to go below them,
and a name belongs to the block it's declared in.

A member of a class is called what its class can call it by: ``C.size`` if it's static, also where
the code says ``this.size``, and ``this.size`` if it isn't.
"""

import itertools
import re
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from joinwright.anchors import Class, Function, Module
from joinwright.backends._cutting import split_lines
from joinwright.backends._order import Item, Level, Ordered, Target, in_order, target_of
from joinwright.backends._regions import regions_in
from joinwright.backends._tree_sitter import Tree
from joinwright.backends._typescript_code import (
    Body,
    Finder,
    defined,
    ends_open,
    goes_on,
    parse_code,
    spaced,
)
from joinwright.backends._typescript_syntax import (
    VALUE,
    Part,
    bound_names,
    declarations,
    end_of_line,
    find_child,
    read,
    start_with_comments,
)
from joinwright.errors import AnchorError
from joinwright.ops._code import InsertInto
from joinwright.ops._region import MARKER

if TYPE_CHECKING:
    from tree_sitter import Node

    from joinwright.backends._typescript_code import _Item as Statement

__all__ = ["typescript_in_order"]

type _Names = frozenset[str]

_NONE: _Names = frozenset()


def typescript_in_order(before: str, after: str, ops: Sequence[InsertInto]) -> Ordered:
    """Move the definitions that a run updated to below what they need; see :func:`in_order`."""
    if not ops or re.search(r"\.d\.[mc]?ts$", ops[0].path):  # it's never run
        return Ordered(after)
    path = ops[0].path
    return in_order(
        before,
        after,
        ops,
        levels=lambda source, target: _levels(source, path, target),
        keys=_keys,
        differs="spacing, quotes, semicolons and comments",
    )


def _keys(op: InsertInto) -> tuple[str, ...]:
    code = parse_code(op.code, op.path, "code", isinstance(target_of(op), Class))
    return tuple(repr(item.shape) for item in code.items)


# --- the bodies of a file --------------------------------------------------------------


def _levels(source: str, path: str, target: Target) -> list[Level] | None:
    """The bodies from the module to ``target``'s; ``None`` if it isn't there."""
    tree = read(source, path)
    anchors: list[Class | Function] = []
    anchor: Target | None = target
    while isinstance(anchor, Class | Function):
        anchors.insert(0, anchor)
        anchor = anchor.within
    finder = Finder(tree, path, "")
    levels: list[Level] = []
    kind, owner = "module", None
    try:
        for step in [Module(), *anchors]:
            if not isinstance(step, Module):
                parent = finder.body(step.within)
                index = finder.find(step, parent)
                levels[-1] = replace(levels[-1], inside=levels[-1].items[index])
                kind, owner = "function", None
                if isinstance(step, Class):
                    node = defined(parent.items[index], step).node.child_by_field_name("name")
                    own = {step.name} if node is None else {step.name, tree.text(node)}
                    kind, owner = "class", _Owner(step.name, frozenset(own))
            levels.append(_level(finder.body(step), kind, owner))
    except AnchorError:
        return None
    return levels


def _level(body: Body, kind: str, owner: "_Owner | None") -> Level:
    lines = split_lines(body.tree.source.decode())
    starts = [0, *itertools.accumulate(len(line.encode()) for line in lines[:-1])]
    regions = regions_in(lines)
    statements: dict[Item, Statement] = {}
    at = {part.start: index for index, part in enumerate(body.parts)}
    last, end = 0, None if body.is_module else body.open
    for statement in body.items:
        first = at[statement.parts[0].start]
        start = _start(body, statement.parts[0], body.parts[last : first + 1], end)
        last = at[statement.parts[-1].start]
        beside = itertools.takewhile(_is_comment, body.parts[last + 1 :])
        end = end_of_line(body.tree, [body.parts[last], *beside], statement.parts[-1])
        top, bottom = (bisect_right(starts, offset) - 1 for offset in (start, end))
        region = next(
            (r.id for r in regions.values() if r.begin < top and bottom < r.end),
            None,
        )
        item = _item(body, statement, owner, region, lines, starts, start, end)
        statements[item] = statement

    def gap(one: Item, other: Item) -> int:
        return int(spaced(statements[one], statements[other]))

    ends = {name: region.end + 1 for name, region in regions.items()}
    return Level(list(statements), kind, gap, regions=ends)


_LICENSE = re.compile(r"copyright|licen[sc]e|spdx", re.IGNORECASE)
# What a tool reads at the top of a file, unlike "eslint-disable-next-line".
_HEADER = re.compile(
    r"(?://|/\*+)\s*(?:eslint-(?:disable|enable|env)(?!-)|eslint\s|tslint:disable(?!-)|@flow"
    r"|@format|@generated|prettier-ignore-start|istanbul ignore file|[cv]8 ignore file"
    r"|biome-ignore-all)"
)


def _start(body: Body, first: Part, among: Sequence[Part], below: int | None) -> int:
    """Where the statement that starts with ``first`` does, with the comments that move with it.

    Args:
        body: What it's in.
        first: Its first part.
        among: What's above that, from the statement before it on.
        below: Where that one ends.
    """
    tree = body.tree
    start = start_with_comments(tree, among, first, below=below, top=body.is_module)
    above = [part for part in among if start <= part.start < first.start]
    header = body.parts[body.parts[0].node.type == "hash_bang_line"]
    if above and body.is_module and above[0] is header:  # it stays at the top of the file
        if any(_LICENSE.search(tree.text(part.node)) for part in above):
            return first.start
        above = _below(above, lambda part: _HEADER.match(tree.text(part.node)) is not None)
    above = _below(above, lambda part: MARKER.search(tree.text(part.node)) is not None)
    return above[0].start if above else first.start


def _is_comment(part: Part) -> bool:
    return part.node.type == "comment"


def _below(among: list[Part], stays: Callable[[Part], bool]) -> list[Part]:
    """The parts below the last one that ``stays``."""
    last = max((i for i, part in enumerate(among) if stays(part)), default=-1)
    return among[last + 1 :]


def _item(
    body: Body,
    statement: "Statement",
    owner: "_Owner | None",
    region: str | None,
    lines: Sequence[str],
    starts: Sequence[int],
    start: int,
    end: int,
) -> Item:
    """Describe ``statement``, which is at ``start`` to ``end`` with its comments."""
    tree = body.tree

    def row(offset: int) -> int:
        return bisect_right(starts, offset) - 1

    opens, closes = tree.starts_line(start), not tree.source[end : tree.line_end(end)].strip()
    top, bottom = row(statement.start), row(end) + 1
    if tree.starts_line(statement.start) and closes:
        code = "".join(lines[top:bottom])
    else:
        code = statement.text
    label = statement.text.splitlines()[0].rstrip().removesuffix(";")
    # The others never move, and a file can have several namespaces of the same name.
    others = ("interface", "type", "import", "namespace")
    named = [d for d in statement.definitions if d.what not in others]
    names = _Reader(tree)
    if owner is None:
        names.statement(statement.nodes)
    else:
        names.member(statement.nodes, owner)
    definition = None
    if len(statement.definitions) == len(named) == 1 and not _is_ambient(statement.node):
        label = named[0].describe()
        definition = named[0].name
        if owner is not None:
            definition = owner.member(definition, static=named[0].static)
    semicolon = None
    if ends_open(statement):
        line = row(statement.end)
        semicolon = line, len(tree.source[starts[line] : statement.end].decode())
    return Item(
        row(start),
        bottom,
        label,
        code,
        (repr(statement.shape),),
        names=frozenset(names.defines),
        gives=frozenset(names.gives),
        certain=frozenset(names.certain),
        maybe=frozenset(names.maybe - names.certain),
        leads={name: frozenset(inside) for name, inside in names.leads.items()},
        definition=definition,
        region=region,
        empty=frozenset(names.empty),
        starts=opens,
        ends=closes,
        semicolon=semicolon,
        goes_on=goes_on(statement),
    )


# --- what the names in it belong to ----------------------------------------------------

_FUNCTIONS = (
    "arrow_function",
    "function_expression",
    "function_declaration",
    "generator_function",
    "generator_function_declaration",
    "method_definition",
)
_CLASSES = ("class", "class_declaration", "abstract_class_declaration")
_BLOCKS = ("statement_block", "switch_body", "for_statement")
_NAMESPACES = ("internal_module", "module")
_PATTERNS = ("object_pattern", "array_pattern", "rest_pattern")
_ASSIGNMENTS = ("assignment_expression", "augmented_assignment_expression")
# What's gone when the file runs, or is there before it does.
_NOT_RUN = (
    "ambient_declaration",
    "export_clause",
    "function_signature",
    "implements_clause",
    "import_statement",
    "interface_declaration",
    "jsx_closing_element",
    "jsx_namespace_name",
    "namespace_export",
    "type_alias_declaration",
    "type_annotation",
    "type_arguments",
    "type_parameters",
)


def _is_ambient(node: "Node") -> bool:
    if node.type == "export_statement":
        return find_child(node, "ambient_declaration") is not None
    return node.type == "ambient_declaration"


def _walk(node: "Node") -> "Iterator[Node]":
    """``node`` and what's in it, without what functions and classes in it hold."""
    stack = [node]
    while stack:
        part = stack.pop()
        yield part
        if part.type not in (*_FUNCTIONS, *_CLASSES, *_NAMESPACES, *_NOT_RUN):
            stack.extend(reversed(part.children))


def _is_var(node: "Node") -> bool:
    """Whether a declarator is that of a ``var``."""
    return node.parent is not None and node.parent.type == "variable_declaration"


def _vars(tree: Tree, node: "Node") -> set[str]:
    """The names of each ``var`` in ``node``, which belong to the function or file around it."""
    names: set[str] = set()
    for part in _walk(node):
        name = None
        if part.type == "variable_declarator" and _is_var(part):
            name = part.child_by_field_name("name")
        elif part.type == "for_in_statement" and find_child(part, "var"):
            name = part.child_by_field_name("left")
        if name is not None:
            names |= set(bound_names(tree, name))
    return names


def _block_names(tree: Tree, node: "Node") -> set[str]:
    """The names that only exist in the block ``node``."""
    statements = list(node.named_children)
    for case in node.named_children:
        if case.type in ("switch_case", "switch_default"):
            statements += case.named_children
    names = {
        d.name
        for d in declarations(tree, statements)
        if VALUE in d.meanings and not _is_var(d.node)
    }
    for statement in statements:  # the parser reads "using x = f()" as an assignment
        first = statement.named_children[0] if statement.named_children else statement
        if find_child(first, "using") and (left := first.child_by_field_name("left")):
            names |= set(bound_names(tree, left))
    return names


def _parameters(node: "Node") -> "list[Node]":
    """The parameters of a function, as patterns, or as nodes that have one."""
    one, several = (node.child_by_field_name(field) for field in ("parameter", "parameters"))
    if one is not None:
        return [one]
    return [] if several is None else [n for n in several.named_children if n.type != "comment"]


# --- what runs -------------------------------------------------------------------------


@dataclass(frozen=True)
class _Owner:
    """The class around some code."""

    name: str
    also: _Names  # what the class can be called in it
    this: str | None = None  # what "this" is: the class, "this" for an instance, or unknown

    def member(self, name: str, *, static: bool) -> str:
        return f"{self.name if static else 'this'}.{name}"

    def inside(self, *, static: bool) -> "_Owner":
        """For the code of a member."""
        return replace(self, this=self.name if static else "this")


@dataclass(frozen=True)
class _Where:
    """Where some code is.

    Args:
        bound: The names that belong to the code around it and not to the file, and what tells
            each apart from others of that name.
        owner: The class it's in.
        passed: Whether it's in a call, which may call a function that's in it.
        later: Whether it's in a function.
        pattern: Whether names in it are given a value, rather than used.
    """

    bound: Mapping[str, str] = field(default_factory=dict)
    owner: _Owner | None = None
    passed: bool = False
    later: bool = False
    pattern: bool = False

    def binding(self, names: Iterable[str], node: "Node") -> "_Where":
        """The same, in ``node``, which has ``names`` of its own."""
        own = {name: f"{name}@{node.start_byte}" for name in names}
        return replace(self, bound={**self.bound, **own}, pattern=False)


class _Reader:
    """The names that statements define, change and need when they run."""

    def __init__(self, tree: Tree) -> None:
        self._tree = tree
        self.defines: set[str] = set()
        self.gives: set[str] = set()
        self.empty: set[str] = set()
        self.certain: set[str] = set()
        self.maybe: set[str] = set()
        self.leads: dict[str, set[str]] = {}

    def statement(self, nodes: "Iterable[Node]") -> None:
        """Read a statement of a file or a function."""
        for node in nodes:
            if _is_ambient(node):
                continue
            declared = _vars(self._tree, node)
            for each in declarations(self._tree, [node]):
                if VALUE in each.meanings and each.what != "function":
                    declared.add(each.name)
                    if each.what == "variable" and each.node.child_by_field_name("value") is None:
                        self.empty.add(each.name)
            self._read(node, _Where())
            self.defines |= declared | (self.gives - self.certain)  # x += 1 only changes it
            self.gives |= declared
        self._finish()

    def member(self, nodes: "Iterable[Node]", owner: _Owner) -> None:
        """Read a member of the class ``owner``."""
        for node in nodes:
            static = find_child(node, "static") is not None
            where = _Where(owner=owner.inside(static=static))
            self._member(node, _Where(owner=owner), where)
            value = node.child_by_field_name("value")
            text = self._name(node)
            if text is None or (value is None and node.type != "method_definition"):
                continue
            name = owner.member(text, static=static)
            if value is not None:
                self.defines.add(name)
                self.gives.add(name)
            if value is None or _has_function(value):
                self._lead([name], value or node, where)
            if value is not None and not static:  # it runs for each instance, but in order
                inside = _Reader(self._tree)
                inside._read(value, where)
                self.certain |= {used for used in inside.certain if used.startswith("this.")}
                self.maybe |= {used for used in inside.maybe if used.startswith("this.")}
        self._finish()

    def _lead(self, names: Iterable[str], node: "Node", where: _Where) -> None:
        """Note that whoever uses ``names`` may use everything in ``node``."""
        inside = _Reader(self._tree)
        inside._read(node, replace(where, later=True))
        for name in names:
            known = where.bound.get(name, name)
            self.leads.setdefault(known, set()).update(inside.certain | inside.maybe)

    def _finish(self) -> None:
        """Put what the functions and classes in a block need in the place of their names, which
        mean nothing outside it."""
        local = {name: self.leads.pop(name) for name in list(self.leads) if "@" in name}
        for names, more in [
            (self.certain, self.maybe),
            (self.maybe, self.maybe),
            *((names, names) for names in self.leads.values()),
        ]:
            todo = [name for name in names if "@" in name]
            seen = set(todo)
            for name in todo:
                found = local.get(name, set())
                more |= {other for other in found if "@" not in other}
                todo += [other for other in found if "@" in other and other not in seen]
                seen |= found
            names -= {name for name in names if "@" in name}

    def _name(self, member: "Node") -> str | None:
        name = member.child_by_field_name("name")
        if name is None or name.type == "computed_property_name":
            return None
        text = self._tree.text(name)
        return text[1:-1] if name.type == "string" else text

    def _use(self, name: str, where: _Where) -> None:
        names = self.maybe if where.later else self.certain
        names.add(where.bound.get(name, name))

    def _give(self, target: "Node", where: _Where) -> None:
        """``target`` gets a value, if it's a name or a pattern."""
        if where.later:
            return
        self.gives |= set(bound_names(self._tree, target)) - set(where.bound)
        if member := self._of_owner(target, where):
            self.gives.add(member)

    def _of_owner(self, node: "Node", where: _Where) -> str | None:
        """``C.size``, if ``node`` is a member of the class around it."""
        thing, name = (node.child_by_field_name(field) for field in ("object", "property"))
        if node.type != "member_expression" or where.owner is None or not (thing and name):
            return None
        owner = where.owner
        if thing.type == "this" and owner.this is not None:
            return f"{owner.this}.{self._tree.text(name)}"
        if thing.type == "identifier" and self._tree.text(thing) in owner.also:
            return owner.member(self._tree.text(name), static=True)
        return None

    def _read(self, node: "Node", where: _Where) -> None:
        """Go through ``node``. It's a loop, since code can be nested deeper than Python can
        recurse."""
        todo = [(node, where)]
        while todo:
            part, at = todo.pop()
            todo += self._inside(part, at)

    def _inside(self, node: "Node", where: _Where) -> "Iterable[tuple[Node, _Where]]":
        """Note what ``node`` itself uses or changes; returns what to read in it, and how."""
        kind, tree = node.type, self._tree
        plain = replace(where, pattern=False)
        self._find_leads(node, plain)
        children = [child for child in node.named_children if child.type != "comment"]
        if kind in _NOT_RUN:
            return []
        if kind in ("identifier", "shorthand_property_identifier"):
            if not where.pattern:
                self._use(tree.text(node), where)
            return []
        if (member := self._of_owner(node, where)) is not None:
            if not where.pattern:
                self._use(member, where)
            return []
        if kind in _FUNCTIONS:
            return self._function(node, plain)
        if kind in _CLASSES:
            return self._class(node, plain)
        if kind in _PATTERNS:
            return [(child, where) for child in children]
        if kind in ("assignment_pattern", "object_assignment_pattern", "pair_pattern"):
            first, last = children
            named = kind == "pair_pattern"  # { key: name }, or name = value
            return [(first, plain if named else where), (last, where if named else plain)]
        if kind in ("as_expression", "satisfies_expression"):
            return [(children[0], where)]
        if kind in (*_ASSIGNMENTS, "update_expression"):
            field = "argument" if kind == "update_expression" else "left"
            target = node.child_by_field_name(field)
            assert target is not None
            self._give(target, where)
            gets = replace(plain, pattern=kind == "assignment_expression")
            return [(child, gets if child == target else plain) for child in children]
        if kind == "variable_declarator":
            name = node.child_by_field_name("name")
            return [(child, replace(plain, pattern=child == name)) for child in children]
        if kind in ("call_expression", "new_expression"):
            return [(child, replace(plain, passed=True)) for child in children]
        if kind == "for_in_statement":
            return self._for_in(node, plain)
        if kind == "catch_clause":
            parameter = node.child_by_field_name("parameter")
            inner = where.binding(() if parameter is None else bound_names(tree, parameter), node)
            return [(child, replace(inner, pattern=child == parameter)) for child in children]
        if kind in _BLOCKS:
            inner = where.binding(_block_names(tree, node), node)
            return [(child, inner) for child in children]
        if kind in _NAMESPACES or kind == "class_static_block":
            body = node.child_by_field_name("body")
            assert body is not None
            return [(body, where.binding(_vars(tree, body), node))]
        if kind == "enum_declaration":
            return self._enum(node, plain)
        if kind == "import_alias":  # import x = A.B
            return [(children[-1], plain)]
        if kind in ("jsx_opening_element", "jsx_self_closing_element"):
            tag = node.child_by_field_name("name")  # <div> is a string, and <Menu> a name
            own = tag is not None and tag.type == "identifier" and tree.text(tag)[0].islower()
            return [(child, plain) for child in children if not (own and child == tag)]
        return [(child, plain) for child in children]

    def _find_leads(self, node: "Node", where: _Where) -> None:
        """If ``node`` gives a function or a class a name of the file, note what that uses.

        It's the same for a name of the block it's in: see :meth:`_finish`.
        """
        if where.later:
            return
        name = value = None
        if node.type.endswith("_declaration") and node.type in (*_FUNCTIONS, *_CLASSES):
            name, value = node.child_by_field_name("name"), node
        elif node.type in _NAMESPACES:
            name, value = node.named_children[0], node
        elif node.type == "variable_declarator":
            name, value = (node.child_by_field_name(field) for field in ("name", "value"))
        elif node.type in _ASSIGNMENTS:
            name, value = (node.child_by_field_name(field) for field in ("left", "right"))
        if name is None or value is None or not (value is node or _has_function(value)):
            return
        self._lead(bound_names(self._tree, name), value, where)

    def _for_in(self, node: "Node", where: _Where) -> "Iterable[tuple[Node, _Where]]":
        left = node.child_by_field_name("left")
        assert left is not None
        inner = where
        if find_child(node, "const") or find_child(node, "let"):
            inner = where.binding(bound_names(self._tree, left), node)
        else:
            self._give(left, where)
        for child in node.named_children:
            yield child, replace(inner, pattern=child == left)

    def _enum(self, node: "Node", where: _Where) -> "Iterable[tuple[Node, _Where]]":
        body = node.child_by_field_name("body")
        assert body is not None
        names, values = set(), []
        for member in body.named_children:
            if (name := self._name(member)) is not None:
                names.add(name)
            if (value := member.child_by_field_name("value")) is not None:
                values.append(value)
        inner = where.binding(names, node)
        return [(value, inner) for value in values]

    def _function(self, node: "Node", where: _Where) -> "Iterable[tuple[Node, _Where]]":
        """What a function needs: nothing until it's called, but for a method's decorators."""
        tree = self._tree
        found: list[tuple[Node, _Where]] = []
        name, body = (node.child_by_field_name(field) for field in ("name", "body"))
        parameters = _parameters(node)
        if name is not None and name.type == "computed_property_name":
            found.append((name, where))
        for part in (node, *parameters):
            decorators = part.children_by_field_name("decorator")
            found += [(decorator, where) for decorator in decorators]
        if body is None or not (where.later or where.passed):
            return found
        patterns = [part.child_by_field_name("pattern") or part for part in parameters]
        own = _vars(tree, body)
        for pattern in patterns:
            own |= set(bound_names(tree, pattern))
        if name is not None and node.type != "method_definition":
            own.add(tree.text(name))
        owner = where.owner
        in_class = node.parent is not None and node.parent.type == "class_body"
        if owner is not None and node.type != "arrow_function" and not in_class:
            owner = replace(owner, this=None)  # it has a "this" of its own
        inner = replace(where.binding(own, node), owner=owner, passed=False, later=True)
        found += [(pattern, replace(inner, pattern=True)) for pattern in patterns]
        defaults = [part.child_by_field_name("value") for part in parameters]
        found += [(part, inner) for part in defaults if part is not None]
        return [*found, (body, inner)]

    def _class(self, node: "Node", where: _Where) -> "Iterable[tuple[Node, _Where]]":
        name, body = (node.child_by_field_name(field) for field in ("name", "body"))
        assert body is not None
        own = "" if name is None else self._tree.text(name)
        for child in node.named_children:
            if child.type in ("decorator", "class_heritage"):
                yield child, where
        inner = where.binding([own], node)
        for member in body.named_children:
            static = find_child(member, "static") is not None
            if where.owner is None:
                owner = _Owner(own, frozenset({own})).inside(static=static)
            else:  # only the names of the class around it matter
                owner = replace(where.owner, this=None)
            self._member(member, inner, replace(inner, owner=owner))

    def _member(self, node: "Node", where: _Where, inside: _Where) -> None:
        """Read a member of a class: its decorators, and what's static, run with the class.

        Args:
            node: The member, or a decorator.
            where: Where the class is.
            inside: The same for the member's own code.
        """
        if node.type == "decorator":
            self._read(node, where)
        elif node.type in ("method_definition", "class_static_block"):
            self._read(node, inside)
        elif node.type == "public_field_definition":
            name, value = (node.child_by_field_name(field) for field in ("name", "value"))
            if name is not None and name.type == "computed_property_name":
                self._read(name, where)
            for decorator in node.children_by_field_name("decorator"):
                self._read(decorator, where)
            static = find_child(node, "static") is not None
            if value is not None and (static or where.later or where.passed):
                self._read(value, replace(inside, later=where.later or not static))


def _has_function(node: "Node") -> bool:
    return any(part.type in (*_FUNCTIONS, *_CLASSES) for part in _walk(node))
