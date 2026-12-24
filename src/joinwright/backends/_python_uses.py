"""Whether a Python file still uses what an edit that's gone from it defined (ADR-0032)."""

import ast
import re
import textwrap
from collections.abc import Iterable, Iterator, Sequence

import libcst as cst

from joinwright._plan import Operation
from joinwright.anchors import Class, Function, Module, Statement, Variable
from joinwright.backends._python_code import Finder
from joinwright.backends._python_remove import block_at
from joinwright.errors import AnchorError
from joinwright.ops._code import InsertInto
from joinwright.ops._imports import AddImport

__all__ = ["defined", "still_uses"]


def still_uses(
    source: str, module: cst.Module, op: Operation, newer: Operation | None = None
) -> str | None:
    """A name that ``op`` defined and that ``source``, the text of ``module``, still uses.

    ``source`` is the file without the edit, so what's in the edit itself doesn't count. What a
    function defines is only looked for in there. A member of a class also counts where it's an
    attribute of anything, since the class of an object isn't known.

    ``newer`` is a new version of ``op`` in ``source``. What's below that
    uses that one, so it doesn't count.
    """
    tree = ast.parse(source)
    if isinstance(op, AddImport):
        if op.names:
            wanted = [alias or name for name, alias in op.aliased_names]
        else:
            wanted = [op.module_alias or op.module_name.partition(".")[0]]
        return _first(wanted, _named(source, tree, tree.body, bound=True))
    if not isinstance(op, InsertInto):
        return None
    wanted = list(defined(ast.parse(textwrap.dedent(op.code)).body))
    if not wanted:
        return None
    if op.position in ("start", "end"):
        assert isinstance(op.anchor, Module | Class | Function)
        within = None if isinstance(op.anchor, Module) else op.anchor
    else:
        assert isinstance(op.anchor, Class | Function | Variable | Statement)
        within = op.anchor.within
    try:
        block = block_at(tree, module, Finder(module, "").container(within))
    except AnchorError:  # what it was in is gone too
        return None
    if not isinstance(within, Class):
        if isinstance(newer, InsertInto):
            code = ast.dump(ast.parse(textwrap.dedent(newer.code)).body[0])
            at = next((i for i, node in enumerate(block) if ast.dump(node) == code), len(block))
            block = block[: at + 1]
        return _first(wanted, _named(source, tree, block))
    used = _named(source, tree, block, in_class=True)
    used |= {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    # super().__init__() finds another one, and Python calls most of them itself.
    return _first([name for name in wanted if not re.fullmatch("__.+__", name)], used)


def _first(wanted: Iterable[str], used: set[str]) -> str | None:
    return next((name for name in wanted if name in used), None)


def defined(body: Iterable[ast.stmt]) -> Iterator[str]:
    """The names that statements define for the code after them."""
    for node in body:
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                yield node.name
            case ast.Import() | ast.ImportFrom():
                yield from (item.asname or item.name.partition(".")[0] for item in node.names)
            case ast.TypeAlias():
                yield node.name.id
            case ast.AnnAssign(target=ast.Name(id=name)):
                yield name
            case ast.Assign():
                # app = wrap(app) only changes what's there.
                own = {part.id for part in ast.walk(node.value) if isinstance(part, ast.Name)}
                yield from (name for name in _stored(node.targets) if name not in own)
            case (
                ast.If()
                | ast.Try()
                | ast.TryStar()
                | ast.For()
                | ast.AsyncFor()
                | ast.While()
                | ast.With()
                | ast.AsyncWith()
            ):
                if isinstance(node, ast.For | ast.AsyncFor):
                    yield from _stored([node.target])
                elif isinstance(node, ast.With | ast.AsyncWith):
                    yield from _stored([item.optional_vars for item in node.items])
                inside = [*node.body, *getattr(node, "orelse", ())]
                for handler in getattr(node, "handlers", ()):
                    inside += handler.body
                yield from defined([*inside, *getattr(node, "finalbody", ())])


def _stored(targets: Iterable[ast.expr | None]) -> Iterator[str]:
    """The names that ``targets`` give a value."""
    for target in targets:
        for part in ast.walk(target) if target is not None else ():
            if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store):
                yield part.id


def _walk(nodes: Sequence[ast.AST], *, in_class: bool) -> Iterator[ast.AST]:
    """Every node in ``nodes``. The names of a class can't be seen in its functions' bodies."""
    stack = list(nodes)
    while stack:
        node = stack.pop()
        yield node
        inside = list(ast.iter_child_nodes(node))
        if in_class and isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            inside = [child for child in inside if child not in node.body]
        stack += inside


def _named(
    source: str,
    tree: ast.Module,
    nodes: Sequence[ast.AST],
    *,
    bound: bool = False,
    in_class: bool = False,
) -> set[str]:
    """The names that ``nodes`` use, in code or in a string that's read as code.

    With ``bound``, also those they only give a value.
    """
    names = set()
    quoted: list[ast.AST | None] = []  # where a string can name something
    for node in _walk(nodes, in_class=in_class):
        match node:
            case ast.Name():
                if bound or not isinstance(node.ctx, ast.Store):
                    names.add(node.id)
                if node.id == "__all__":
                    quoted += [stmt for stmt in tree.body if node in ast.walk(stmt)]
            case ast.AugAssign(target=ast.Name(id=name)):
                names.add(name)
            case ast.Global() | ast.Nonlocal():
                names.update(node.names)
            case ast.arg() | ast.AnnAssign():
                quoted.append(node.annotation)
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                quoted.append(node.returns)
            case ast.Subscript():  # Optional["User"]
                quoted.append(node.slice)
            case ast.TypeAlias():
                quoted.append(node.value)
            case ast.TypeVar() | ast.ParamSpec() | ast.TypeVarTuple():  # def f[T: "User"]
                quoted += ast.iter_child_nodes(node)
            case ast.Call() if _WITH_TYPES.fullmatch(ast.unparse(node.func)):
                quoted += [*node.args, *node.keywords]
    texts = [
        part.value
        for place in quoted
        if place is not None
        for part in ast.walk(place)
        if isinstance(part, ast.Constant) and isinstance(part.value, str)
    ]
    for text in [*texts, *_TYPE_COMMENT.findall(source)]:
        names.update(re.findall(r"[^\W\d]\w*", text))
    return names


_WITH_TYPES = re.compile(r"(?:\w+\.)*(?:cast|TypeVar|NewType|ForwardRef|TypeAliasType)")
_TYPE_COMMENT = re.compile(r"#[ \t]*type:(.*)")
