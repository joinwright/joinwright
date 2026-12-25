"""What the statements of a Python file define and need, to put them in order (ADR-0034)."""

import ast
import re
import textwrap
from collections.abc import Callable, Iterable, Mapping, Sequence

from joinwright.anchors import Class, Function
from joinwright.backends._cutting import split_lines
from joinwright.backends._order import Item, Level, Ordered, Target, in_order
from joinwright.backends._regions import Region, regions_in
from joinwright.ops._code import InsertInto
from joinwright.ops._region import MARKER

__all__ = ["python_in_order"]

type _Function = ast.FunctionDef | ast.AsyncFunctionDef
type _Definition = _Function | ast.ClassDef

_NOTHING: frozenset[str] = frozenset()


def python_in_order(before: str, after: str, ops: Sequence[InsertInto]) -> Ordered:
    """Move the definitions that a run updated to below what they need; see :func:`in_order`."""
    if any(op.path.endswith(".pyi") for op in ops):  # it's never run
        return Ordered(after)
    return in_order(
        before, after, ops, levels=_levels, keys=_keys, differs="spacing, quotes and comments"
    )


def _keys(op: InsertInto) -> tuple[str, ...]:
    try:
        return tuple(map(ast.dump, ast.parse(textwrap.dedent(op.code)).body))
    except SyntaxError:  # it's newer than the Python that runs joinwright, though libcst reads it
        return ()


def _levels(source: str, target: Target) -> list[Level] | None:
    """The bodies from the module to ``target``'s; ``None`` if it isn't there."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    lines = split_lines(source)
    lazy = any(
        isinstance(node, ast.ImportFrom)
        and node.module == "__future__"
        and any(name.name == "annotations" for name in node.names)
        for node in tree.body
    )
    path: list[Class | Function] = []
    anchor = target
    while isinstance(anchor, Class | Function):
        path.insert(0, anchor)
        anchor = anchor.within  # type: ignore[assignment]
    regions = regions_in(lines)
    levels, body, kind = [], tree.body, "module"
    ends = {name: region.end + 1 for name, region in regions.items()}
    for step in path:
        items, groups = _items(lines, body, regions, lazy=lazy)
        wanted = ast.ClassDef if isinstance(step, Class) else ast.FunctionDef | ast.AsyncFunctionDef
        found = [
            (item, node)
            for item, group in zip(items, groups, strict=True)
            for node in group
            if isinstance(node, wanted) and node.name == step.name
        ]
        if len(found) != 1:
            return None
        inside, definition = found[0]
        levels.append(Level(items, kind, _gap(kind), inside, ends))
        body, kind = definition.body, "class" if isinstance(step, Class) else "function"
    items, _ = _items(lines, body, regions, lazy=lazy)
    return [*levels, Level(items, kind, _gap(kind), regions=ends)]


def _gap(kind: str) -> Callable[[Item, Item], int]:
    """Blank lines go around a function or class: two in a module, and one in a body."""
    lines = 2 if kind == "module" else 1
    return lambda one, other: 0 if one.definition is other.definition is None else lines


def _items(
    lines: Sequence[str],
    body: Sequence[ast.stmt],
    regions: Mapping[str, Region],
    *,
    lazy: bool,
) -> tuple[list[Item], list[list[ast.stmt]]]:
    groups: list[list[ast.stmt]] = []
    for node in body:
        if groups and _start(node) < (groups[-1][-1].end_lineno or 0):
            groups[-1].append(node)  # a = 1; b = 2
        else:
            groups.append([node])
    items = []
    end = 0
    for number, group in enumerate(groups):
        start = _start(group[0])
        following = _start(groups[number + 1][0]) if number + 1 < len(groups) else len(lines)
        first = _comments_above(lines, start, end)
        end = _comments_below(lines, group[-1], following)
        region = next((r.id for r in regions.values() if r.begin < start and end <= r.end), None)
        items.append(_item(lines, group, first, start, end, region, lazy=lazy))
    return items, groups


def _start(node: ast.stmt) -> int:
    """The first line of ``node``, counted from 0."""
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)]) - 1
    return node.lineno - 1


_HEADER = re.compile(r"#!|#.*coding[:=]|#\s*(?:ruff|flake8|mypy|pylint|pyright|isort|fmt)\s*:")
_LICENSE = re.compile(r"copyright|licen[sc]e|spdx", re.IGNORECASE)


def _comments_above(lines: Sequence[str], start: int, end: int) -> int:
    """The first line of the comment directly above ``start``, below the line ``end``."""
    first = start
    while first > end and lines[first - 1].lstrip().startswith("#"):
        if MARKER.search(lines[first - 1]):
            return first
        first -= 1
    if first == 0:  # the file's header stays at the top
        if any(_LICENSE.search(line) for line in lines[:start]):
            return start
        first = max((i + 1 for i in range(start) if _HEADER.match(lines[i])), default=0)
    return first


def _comments_below(lines: Sequence[str], node: ast.stmt, following: int) -> int:
    """The line after ``node``, with the comments that end its block."""
    end = node.end_lineno or 0
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        for number in range(end, following):
            line = lines[number]
            if line.lstrip().startswith("#"):
                if len(line) - len(line.lstrip()) <= node.col_offset:
                    break
                end = number + 1
    return end


def _item(
    lines: Sequence[str],
    nodes: Sequence[ast.stmt],
    first: int,
    start: int,
    end: int,
    region: str | None,
    *,
    lazy: bool,
) -> Item:
    code = "".join(lines[start:end])
    label, definition = textwrap.dedent(code).splitlines()[0].rstrip(), None
    if len(nodes) == 1 and isinstance(
        node := nodes[0], ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
    ):
        definition = node.name
        label = f"{'class' if isinstance(node, ast.ClassDef) else 'function'} {node.name!r}"
    elif nodes[0].lineno == nodes[-1].end_lineno:  # without the comment at the end of the line
        line = lines[start].encode()
        label = line[nodes[0].col_offset : nodes[-1].end_col_offset].decode()
    names = _Names(lazy=lazy)
    names.run(nodes)
    return Item(
        first,
        end,
        label,
        code,
        tuple(map(ast.dump, nodes)),
        names=frozenset(names.defines),
        gives=frozenset(names.gives),
        deletes=frozenset(names.deletes),
        certain=frozenset(names.certain),
        maybe=frozenset(names.maybe - names.certain),
        leads=_leads(nodes),
        definition=definition,
        region=region,
    )


def _leads(nodes: Iterable[ast.stmt]) -> Mapping[str, frozenset[str]]:
    """The names in the code of each function and class, also those in an ``if``, for example."""
    found: dict[str, set[str]] = {}

    def add(name: str, node: ast.stmt) -> None:
        inside = _Names(deep=True)
        inside.run([node])
        found.setdefault(name, set()).update(inside.certain | inside.maybe)

    todo = list(nodes)
    for node in todo:
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                add(node.name, node)
            case ast.Assign(value=value) | ast.AnnAssign(value=ast.expr() as value):
                if any(isinstance(part, ast.Lambda) for part in ast.walk(value)):
                    for name in _bound([node]):
                        add(name, node)
            case _:
                todo += [part for part in _blocks(node) if isinstance(part, ast.stmt)]
    return {name: frozenset(names) for name, names in found.items()}


def _blocks(node: ast.AST) -> Iterable[ast.AST]:
    """The statements in ``node``, such as an ``if``, and in its branches."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.ExceptHandler | ast.match_case):
            yield from _blocks(child)
        else:
            yield child


def _own(nodes: Iterable[ast.AST]) -> Iterable[ast.AST]:
    """Everything in ``nodes`` whose names are those of the body they're in: not what's inside a
    function or class, and not the targets of a comprehension, though a ``:=`` in one is."""
    todo = list(nodes)
    for node in todo:
        yield node
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() | ast.Lambda():
                pass
            case ast.comprehension():
                todo += [node.iter, *node.ifs]
            case _:
                todo += ast.iter_child_nodes(node)


def _bound(nodes: Iterable[ast.AST]) -> set[str]:
    """The names that ``nodes`` give a value, which they still have afterwards."""
    names: set[str] = set()
    for node in _own(nodes):
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                names.add(node.name)
            case ast.Name(ctx=ast.Store()):
                names.add(node.id)
            case ast.Import() | ast.ImportFrom():
                names |= {item.asname or item.name.partition(".")[0] for item in node.names}
            case ast.MatchAs(name=str(name)) | ast.MatchStar(name=str(name)):
                names.add(name)
            case ast.MatchMapping(rest=str(name)):
                names.add(name)
    return names


def _deleted(nodes: Iterable[ast.AST]) -> set[str]:
    """The names that ``nodes`` delete. ``except … as e`` does that at the end of its block."""
    names: set[str] = set()
    for node in _own(nodes):
        match node:
            case ast.Name(ctx=ast.Del()):
                names.add(node.id)
            case ast.ExceptHandler(name=str(name)):
                names.add(name)
    return names


class _Names:
    """The names that statements define, change and need when they run.

    Args:
        lazy: Whether annotations aren't evaluated.
        deep: Whether to count what's in functions too, as if they were called.
    """

    def __init__(self, *, lazy: bool = False, deep: bool = False) -> None:
        self._lazy = lazy
        self._deep = deep
        self.defines: set[str] = set()
        self.gives: set[str] = set()
        self.deletes: set[str] = set()
        self.certain: set[str] = set()
        self.maybe: set[str] = set()

    def run(self, nodes: Iterable[ast.stmt]) -> None:
        for node in nodes:
            self._outer(node)
            self._statements([node], _NOTHING, set(), self.certain)

    def _outer(self, node: ast.stmt) -> None:
        """What ``node`` does to the names of the body it's in."""
        gives = _bound([node])
        used = _Names()
        if isinstance(node, ast.Assign | ast.AugAssign):  # app = wrap(app) only changes it
            used._statements([node], _NOTHING, set(), used.certain)
        elif isinstance(node, ast.AnnAssign) and node.value is None:
            gives = set()
        self.deletes |= _deleted([node])
        self.gives |= gives
        self.defines |= gives - used.certain

    def _statements(
        self, nodes: Iterable[ast.stmt], bound: frozenset[str], local: set[str], names: set[str]
    ) -> None:
        """Go through ``nodes`` in order.

        Args:
            nodes: The statements.
            bound: The names that the code around them has of its own, also for functions in them.
            local: The names that they have given a value so far. A class's functions can't see
                those.
            names: Where the names go that they need.
        """

        def expressions(*parts: ast.AST | None) -> None:
            for part in parts:
                if part is not None:
                    self._expression(part, bound, local, names)

        for node in nodes:
            match node:
                case ast.FunctionDef() | ast.AsyncFunctionDef():
                    self._function(node, bound, local, names)
                case ast.ClassDef():
                    expressions(*node.decorator_list)
                    inner = bound | _parameters(node)
                    for part in [*node.bases, *node.keywords]:
                        self._expression(part, inner, local, names)
                    self._statements(node.body, inner, set(), names)
                case ast.AnnAssign():
                    expressions(node.value)
                    if not self._lazy:
                        expressions(node.annotation)
                    expressions(node.target)
                case ast.AugAssign():
                    expressions(node.value, node.target)
                    if isinstance(node.target, ast.Name):
                        self._use(node.target.id, bound, local, names)
                case ast.For() | ast.AsyncFor():
                    expressions(node.iter, node.target)
                    local |= _bound([node.target])
                    self._statements([*node.body, *node.orelse], bound, local, names)
                case ast.With() | ast.AsyncWith():
                    for item in node.items:
                        expressions(item.context_expr, item.optional_vars)
                        local |= _bound([item])
                    self._statements(node.body, bound, local, names)
                case ast.Match():
                    expressions(node.subject)
                    for case in node.cases:
                        local |= _bound([case.pattern])
                        expressions(case.pattern, case.guard)
                        self._statements(case.body, bound, local, names)
                case ast.Try() | ast.TryStar():
                    self._statements(node.body, bound, local, names)
                    for handler in node.handlers:
                        expressions(handler.type)
                        caught = {handler.name} if handler.name else set()
                        self._statements(handler.body, bound, local | caught, names)
                    self._statements([*node.orelse, *node.finalbody], bound, local, names)
                case ast.If() | ast.While():
                    expressions(node.test)
                    self._statements([*node.body, *node.orelse], bound, local, names)
                case ast.TypeAlias():  # evaluated when it's used
                    pass
                case _:
                    expressions(node)
            if not isinstance(node, ast.AnnAssign) or node.value is not None:
                local |= _bound([node])

    def _function(
        self, node: _Function, bound: frozenset[str], local: set[str], names: set[str]
    ) -> None:
        arguments = node.args
        for part in [*node.decorator_list, *arguments.defaults, *arguments.kw_defaults]:
            if part is not None:
                self._expression(part, bound, local, names)
        inner = bound | _parameters(node)
        every = _arguments(arguments)
        if not self._lazy:
            for annotation in [*(argument.annotation for argument in every), node.returns]:
                if annotation is not None:
                    self._expression(annotation, inner, local, names)
        if self._deep:
            shared = {
                name
                for part in ast.walk(node)
                if isinstance(part, ast.Global)
                for name in part.names
            }
            own = {argument.arg for argument in every}
            own |= (_bound(node.body) | _deleted(node.body)) - shared
            self._statements(node.body, inner | own, set(), names)

    def _expression(
        self,
        node: ast.AST,
        bound: frozenset[str],
        local: set[str],
        names: set[str],
        *,
        passed: bool = False,
    ) -> None:
        """Go through an expression. ``passed`` is whether it's in the arguments of a call."""
        match node:
            case ast.Name(ctx=ast.Load()):
                self._use(node.id, bound, local, names)
            case ast.Lambda(args=arguments, body=body):
                for default in [*arguments.defaults, *arguments.kw_defaults]:
                    if default is not None:
                        self._expression(default, bound, local, names, passed=passed)
                if passed or self._deep:
                    own = {argument.arg for argument in _arguments(arguments)}
                    self._expression(body, bound | own, set(), self.maybe)
            case ast.ListComp() | ast.SetComp() | ast.GeneratorExp() | ast.DictComp():
                first, *others = node.generators
                self._expression(first.iter, bound, local, names, passed=passed)
                inner = bound | _bound([generator.target for generator in node.generators])
                parts: list[ast.AST] = (
                    [node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt]
                )
                parts += [part for other in others for part in (other.iter, *other.ifs)]
                for part in parts:
                    self._expression(part, inner, set(), names, passed=passed)
            case ast.Call():
                called = isinstance(node.func, ast.Lambda)
                self._expression(node.func, bound, local, names, passed=called)
                for part in [*node.args, *node.keywords]:
                    self._expression(part, bound, local, names, passed=True)
            case _:
                for child in ast.iter_child_nodes(node):
                    self._expression(child, bound, local, names, passed=passed)

    def _use(self, name: str, bound: frozenset[str], local: set[str], names: set[str]) -> None:
        if name not in bound and name not in local:
            names.add(name)


def _parameters(node: _Definition) -> set[str]:
    """The type parameters, as ``T`` in ``def f[T]()``."""
    return {parameter.name for parameter in node.type_params}  # type: ignore[attr-defined]


def _arguments(node: ast.arguments) -> list[ast.arg]:
    every = [*node.posonlyargs, *node.args, *node.kwonlyargs]
    return every + [argument for argument in (node.vararg, node.kwarg) if argument is not None]
