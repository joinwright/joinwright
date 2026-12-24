"""Whether an import would change what a name means in a Python file (ADR-0034)."""

import ast
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from joinwright.backends._python_uses import defined
from joinwright.errors import ConflictError
from joinwright.ops._imports import AddImport

__all__ = ["check_names"]


@dataclass(frozen=True)
class _Bound:
    """A name that the code of a module gives a value, outside functions and classes."""

    name: str
    node: ast.stmt
    imported: str | None  # "os.path" for both import os.path as p and from os import path as p
    within: ast.stmt | None  # the outermost if or try it's in
    for_types: bool  # under if TYPE_CHECKING


def check_names(source: str, op: AddImport, names: Iterable[tuple[str, str | None]]) -> list[str]:
    """Check that importing ``names``, which ``source`` doesn't do at its top level, changes
    what none of them means. Return those that it imports in an ``if`` or ``try`` with an
    alternative, as in ``try: import tomllib``, ``except ImportError: import tomli as tomllib``.

    Args:
        source: The file's text.
        op: The import.
        names: The names of ``op`` to check, with their aliases; for ``import module``, the module
            with its alias.

    Raises:
        ConflictError: if the file has another import or a definition of one of the names.
    """
    try:
        bound = list(_bound(ast.parse(source).body))
    except SyntaxError:  # it's newer than the Python that runs joinwright, though libcst reads it
        return []
    there = []
    for name, alias in names:
        local, imported = _meaning(op.module_name if op.names else None, name, alias)
        same = [b for b in bound if b.name == local and b.imported == imported]
        others = [b for b in bound if b.name == local and b.imported != imported]
        if not others:
            continue
        if any(
            b.within is not None and not b.for_types and all(o.within is b.within for o in others)
            for b in same
        ):
            there.append(name)
            continue
        raise _conflict(op, others[0])
    return there


def _conflict(op: AddImport, other: _Bound) -> ConflictError:
    where = f"AddImport {op.path!r}"
    match other.node:
        case ast.ImportFrom(module=module, level=level):
            origin = f"from {'.' * level}{module or ''}"
        case ast.Import():
            origin = f"of {other.imported}"
        case _:
            kinds = {ast.FunctionDef: "function", ast.AsyncFunctionDef: "function"}
            kind = kinds.get(type(other.node), "variable")
            if isinstance(other.node, ast.ClassDef):
                kind = "class"
            return ConflictError(
                f"{where}: the file already has a {kind} named {other.name!r}, on line"
                f" {other.node.lineno}, so the code that uses it would change its meaning",
                hint=f"Rename it in {op.path} and run again, or import the new one with an alias.",
            )
    return ConflictError(
        f"{where}: {other.name!r} is already the name of another import, {origin}, so the code"
        " that uses it would change its meaning",
        hint=f"Rename one of the two in {op.path} and run again.",
    )


def _meaning(module: str | None, name: str, alias: str | None) -> tuple[str, str]:
    """The name that an import binds, and what to."""
    if module is not None:
        return alias or name, f"{module}.{name}"
    if alias is not None:
        return alias, name
    package = name.partition(".")[0]  # import xml.dom and import xml.sax both bind xml
    return package, package


def _bound(
    body: Iterable[ast.stmt], within: ast.stmt | None = None, for_types: bool = False
) -> Iterator[_Bound]:
    for node in body:
        if isinstance(node, ast.Import | ast.ImportFrom):
            module = None
            if isinstance(node, ast.ImportFrom):
                module = "." * node.level + (node.module or "")
            for item in node.names:
                local, imported = _meaning(module, item.name, item.asname)
                yield _Bound(local, node, imported, within, for_types)
            continue
        blocks = [getattr(node, field, ()) for field in ("body", "orelse", "finalbody")]
        blocks += [handler.body for handler in getattr(node, "handlers", ())]
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            blocks = []
        inside = {name for block in blocks for name in defined(block)}
        for name in dict.fromkeys(defined([node])):
            if name not in inside:
                yield _Bound(name, node, None, within, for_types)
        outer = node if within is None and isinstance(node, ast.If | ast.Try) else within
        typing = isinstance(node, ast.If) and ast.unparse(node.test).endswith("TYPE_CHECKING")
        for number, block in enumerate(blocks):
            yield from _bound(block, outer, for_types or (typing and number == 0))
