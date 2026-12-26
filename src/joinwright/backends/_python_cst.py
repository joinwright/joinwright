"""The Python edit backend, built on libcst so comments and formatting are preserved."""

import ast
import dataclasses
import io
import re
import textwrap
import tokenize
from collections.abc import Iterator, Sequence
from typing import Literal

import libcst as cst
from libcst.helpers import get_full_name_for_node

from joinwright._plan import Operation
from joinwright.backends._anchors import supports_anchor
from joinwright.backends._comments import Updated
from joinwright.backends._cst_layout import (
    append_item,
    comment_block_start,
    is_docstring,
    is_import,
)
from joinwright.backends._order import Ordered
from joinwright.backends._python_code import append_to_list, identity, insert_into
from joinwright.backends._python_names import check_names
from joinwright.backends._python_order import python_in_order
from joinwright.backends._python_remove import remove
from joinwright.backends._python_replace import replace, same_code, same_thing, update
from joinwright.backends._python_uses import still_uses
from joinwright.backends._regions import apply_outside
from joinwright.errors import ParseError, UnsupportedOperationError
from joinwright.ops._code import AppendToList, InsertInto
from joinwright.ops._imports import AddImport

__all__ = ["PythonBackend"]

_PARSER_PREFIX = re.compile(r"^\w+ error: (?:error at \d+:\d+: )?")


class PythonBackend:
    """Applies Python edits to ``.py`` and ``.pyi`` files.

    Supports :class:`~joinwright.ops.AddImport`, and :class:`~joinwright.ops.InsertInto`
    and :class:`~joinwright.ops.AppendToList` with the anchors in
    :mod:`joinwright.anchors`; what each anchor means in Python is described in
    :mod:`joinwright.backends._python_code` (ADR-0015).
    """

    name = "python"
    extensions = (".py", ".pyi")

    def supports(self, op: Operation) -> bool:
        """Return whether this backend implements ``op``, including its anchor."""
        if isinstance(op, (InsertInto, AppendToList)):
            return supports_anchor(op.anchor)
        return isinstance(op, AddImport)

    def validate(self, source: str, path: str) -> None:
        """Check that ``source`` parses as Python.

        Raises:
            ParseError: naming ``path`` and the line and column of the problem.
        """
        parse(source, path)

    def identity(self, op: Operation) -> str | None:
        """What identifies ``op`` across changes to its code: the definition it inserts.

        ``"function 'name'"`` or ``"class 'Name'"`` for an ``InsertInto`` of one function
        or class, so the manifest can update it in place (ADR-0016); otherwise ``None``.
        """
        return identity(op) if isinstance(op, InsertInto) else None

    def equivalent(self, a: str, b: str) -> bool:
        """Return whether ``a`` and ``b`` have the same syntax tree and the same comments.

        ``False`` if either doesn't parse. Used to tell reformatting from a hand edit.
        """
        shape = _shape(a)
        return shape is not None and shape == _shape(b)

    def apply(self, source: str, op: Operation) -> str:
        """Return ``source`` with ``op`` applied.

        Raises:
            ParseError: if ``source`` isn't valid Python.
            UnsupportedOperationError: if ``op`` isn't a Python operation.
        """
        return apply_outside(
            source,
            op,
            apply=_apply,
            parses=lambda text: _shape(text) is not None,
            placeholders=_placeholders,
        )

    def remove(self, source: str, op: Operation) -> str:
        """Return ``source`` without what ``op`` put there; see :class:`EditBackend`.

        Raises:
            ConflictError: with the reason, if it has to stay.
        """
        text = source.removeprefix("\ufeff")
        return source[: len(source) - len(text)] + remove(text, parse(text, op.path), op)

    def same_thing(self, old: Operation, new: Operation) -> bool:
        """Whether ``new`` is a new version of ``old`` (ADR-0034); see :class:`EditBackend`."""
        return isinstance(old, InsertInto) and isinstance(new, InsertInto) and same_thing(old, new)

    def replace(self, source: str, old: Operation, new: Operation) -> str:
        """Return ``source`` with ``new`` where ``old`` is; see :class:`EditBackend`.

        Raises:
            ConflictError: with the reason, if that isn't possible.
        """
        text = source.removeprefix("\ufeff")
        module = parse(text, old.path)
        if isinstance(old, InsertInto) and isinstance(new, InsertInto):
            result = replace(module, old, new)
        else:
            result = self.apply(self.remove(text, old), new)
            assert isinstance(new, AddImport)
            swapped = _swapped(module, old, new)
            # Not if the new one joined another import, or the old one still has other names.
            if swapped is not None and len(parse(result, old.path).body) == len(module.body):
                result = swapped
        return source[: len(source) - len(text)] + result

    def same_code(self, old: Operation, new: Operation) -> bool:
        """Whether only comments and layout differ (ADR-0037)."""
        return isinstance(old, InsertInto) and isinstance(new, InsertInto) and same_code(old, new)

    def update(self, source: str, known: Sequence[Operation], new: Operation) -> Updated | None:
        """``source`` with a new version of a definition or statement, and what happens to its
        comments (ADR-0037); ``None`` if it's neither. ``known`` is what runs have recorded."""
        olds = [op for op in known if isinstance(op, InsertInto)]
        if not isinstance(new, InsertInto) or (not olds and identity(new) is None):
            return None
        text = source.removeprefix("\ufeff")
        updated = update(parse(text, new.path), olds, new)
        if updated is None:
            return None
        bom = source[: len(source) - len(text)]
        return dataclasses.replace(updated, text=bom + updated.text)

    def in_order(self, before: str, after: str, ops: Sequence[Operation]) -> Ordered:
        """Move updated definitions to below what they need; see :class:`EditBackend`."""
        text = after.removeprefix("\ufeff")
        inserts = [op for op in ops if isinstance(op, InsertInto)]
        result = python_in_order(before.removeprefix("\ufeff"), text, inserts)
        return dataclasses.replace(result, text=after[: len(after) - len(text)] + result.text)

    def still_uses(self, source: str, op: Operation, newer: Operation | None = None) -> str | None:
        """A name from ``op`` that ``source`` uses without it; see :class:`EditBackend`."""
        text = source.removeprefix("\ufeff")
        return still_uses(text, parse(text, op.path), op, newer)


def _apply(source: str, op: Operation) -> str:
    # libcst drops a byte order mark; keep it.
    bom = "\ufeff" if source.startswith("\ufeff") else ""
    module = parse(source, op.path)
    match op:
        case AddImport():
            module = add_import(module, op)
        case InsertInto():
            module = insert_into(module, op)
        case AppendToList():
            module = append_to_list(module, op)
        case _:
            raise UnsupportedOperationError(
                f"the python backend has no handler for {type(op).__name__}"
            )
    return bom + module.code


def _placeholders(name: str, content: str, op: Operation) -> Iterator[str]:
    """What stands for a region: a statement that's like its first ones, so that code for the
    start of the file goes after a docstring or imports in it."""
    try:
        body = ast.parse(textwrap.dedent(content)).body
    except SyntaxError:  # it isn't whole statements, e.g. it's in a list
        body = []
    match body[0] if body else None:
        case ast.Expr(value=ast.Constant(value=str())):
            if len(body) > 1 and isinstance(op, AddImport) and op.module_name == "__future__":
                return  # it has to go between the two
            yield f'"{name}"'
        case ast.ImportFrom(module="__future__"):
            yield f"import {name}"
        case ast.Import() | ast.ImportFrom():
            # An import goes above code in the region, but code goes below imports in it.
            only_imports = all(isinstance(node, ast.Import | ast.ImportFrom) for node in body)
            if only_imports or not isinstance(op, AddImport):
                yield f"import {name}"
    yield f"{name},"  # a statement, or an item


def _shape(source: str) -> tuple[str, list[str]] | None:
    """The syntax tree and comments of ``source``, or ``None`` if it doesn't parse."""
    source = source.removeprefix("\ufeff")
    try:
        tree = ast.dump(ast.parse(source))
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        comments = [token.string.rstrip() for token in tokens if token.type == tokenize.COMMENT]
    except (SyntaxError, ValueError, tokenize.TokenError):
        return None
    return tree, comments


def parse(source: str, path: str) -> cst.Module:
    """Parse ``source``, the text of ``path``, as a Python module.

    Raises:
        ParseError: naming ``path`` and the line and column of the problem.
    """
    source = source.removeprefix("\ufeff")
    try:
        return cst.parse_module(source)
    except cst.ParserSyntaxError as exc:
        # Python's own parser gives better messages and positions than libcst's.
        try:
            ast.parse(source, filename=path)
        except SyntaxError as syntax:
            raise ParseError(
                f"{path!r} isn't valid Python: line {syntax.lineno}, column {syntax.offset}:"
                f" {syntax.msg}",
                hint=f"Fix the syntax error in {path} and run again.",
            ) from exc
        detail = _PARSER_PREFIX.sub("", exc.message)
        raise ParseError(
            f"{path!r} uses syntax that joinwright's Python parser (libcst) doesn't support"
            f" yet: line {exc.editor_line}, column {exc.editor_column}: {detail}"
        ) from exc


# --- AddImport -------------------------------------------------------------------------

type _Binding = (
    tuple[Literal["import"], str, str | None] | tuple[Literal["from"], str, str, str | None]
)


def add_import(module: cst.Module, op: AddImport) -> cst.Module:
    """Return ``module`` with the import ``op`` describes, unless it's already there.

    Raises:
        ConflictError: if one of its names means something else in the file (ADR-0034).
    """
    present = _bindings(module.body)
    if not op.names:
        name, alias = op.module_name, op.module_alias
        if ("import", name, _alias(name, alias)) in present:
            return module
        if check_names(module.code, op, [(name, alias)]):
            return module
        return _insert_import(module, _simple_statement(str(op)))
    missing = [
        (name, alias)
        for name, alias in op.aliased_names
        if ("from", op.module_name, name, _alias(name, alias)) not in present
    ]
    there = check_names(module.code, op, missing) if missing else ()
    missing = [(name, alias) for name, alias in missing if name not in there]
    if not missing:
        return module
    for index, statement in enumerate(module.body):
        node = _mergeable_from(statement, op.module_name)
        if node is not None:
            assert isinstance(statement, cst.SimpleStatementLine)
            merged = _append_names(node, missing)
            line = statement.with_changes(
                body=[merged if small is node else small for small in statement.body]
            )
            return module.with_changes(body=_replaced(module.body, index, line))
    names = ", ".join(name if alias is None else f"{name} as {alias}" for name, alias in missing)
    statement = _simple_statement(f"from {op.module_name} import {names}")
    # Python only accepts __future__ imports before any other statement but the docstring.
    return _insert_import(module, statement, first=op.module_name == "__future__")


def _simple_statement(code: str) -> cst.SimpleStatementLine:
    statement = cst.parse_statement(f"{code}\n")
    assert isinstance(statement, cst.SimpleStatementLine)
    return statement


def _swapped(module: cst.Module, old: Operation, new: AddImport) -> str | None:
    """The code of ``module`` with the statement ``new`` for one that only imports ``old``."""
    code = _simple_statement(str(old))
    wanted = _bindings([code])
    for index, line in enumerate(module.body):
        if _bindings([line]) == wanted and new.module_name != "__future__":
            line = line.with_changes(body=_simple_statement(str(new)).body)
            return module.with_changes(body=_replaced(module.body, index, line)).code
    return None


def _alias(name: str, alias: str | None) -> str | None:
    """``import os as os`` binds the same name as ``import os``."""
    return None if alias == name else alias


def _module_name(node: cst.ImportFrom) -> str:
    dots = "".join("." for _ in node.relative)
    return dots + (get_full_name_for_node(node.module) or "" if node.module else "")


def _bindings(body: Sequence[cst.BaseStatement]) -> set[_Binding]:
    """The imports made by module-level import statements (not nested in ``if`` etc.)."""
    found: set[_Binding] = set()
    for statement in body:
        if not isinstance(statement, cst.SimpleStatementLine):
            continue
        for small in statement.body:
            if isinstance(small, cst.Import):
                for alias in small.names:
                    name = get_full_name_for_node(alias.name) or ""
                    found.add(("import", name, _alias(name, _asname(alias))))
            elif isinstance(small, cst.ImportFrom) and not isinstance(small.names, cst.ImportStar):
                module = _module_name(small)
                for alias in small.names:
                    name = get_full_name_for_node(alias.name) or ""
                    found.add(("from", module, name, _alias(name, _asname(alias))))
    return found


def _asname(alias: cst.ImportAlias) -> str | None:
    if alias.asname is None:
        return None
    return get_full_name_for_node(alias.asname.name)


def _mergeable_from(statement: cst.BaseStatement, module: str) -> cst.ImportFrom | None:
    if not isinstance(statement, cst.SimpleStatementLine):
        return None
    for small in statement.body:
        if (
            isinstance(small, cst.ImportFrom)
            and not isinstance(small.names, cst.ImportStar)
            and _module_name(small) == module
        ):
            return small
    return None


def _append_names(node: cst.ImportFrom, names: list[tuple[str, str | None]]) -> cst.ImportFrom:
    """Add ``names`` after the last name of ``node``, in the style of the existing ones."""
    aliases = list(node.names)  # type: ignore[arg-type]  # not ImportStar, checked above
    opening = node.lpar.whitespace_after if node.lpar is not None else None
    closing = node.rpar.whitespace_before if node.rpar is not None else None
    for name, alias in names:
        aliases, closing = append_item(aliases, _import_alias(name, alias), opening, closing)
    if node.rpar is not None and closing is not None:
        return node.with_changes(
            names=aliases, rpar=node.rpar.with_changes(whitespace_before=closing)
        )
    return node.with_changes(names=aliases)


def _import_alias(name: str, alias: str | None) -> cst.ImportAlias:
    asname = None if alias is None else cst.AsName(name=cst.Name(alias))
    return cst.ImportAlias(name=cst.Name(name), asname=asname)


def _insert_import(
    module: cst.Module, statement: cst.SimpleStatementLine, *, first: bool = False
) -> cst.Module:
    """Insert an import statement after the imports at the top of ``module``.

    With ``first``, insert it before them instead, directly after the docstring.
    """
    body = list(module.body)
    start = 1 if body and is_docstring(body[0]) else 0
    index = start
    while not first and index < len(body) and is_import(body[index]):
        index += 1
    if index > start:  # after the last import at the top: no blank lines needed
        body.insert(index, statement)
        return module.with_changes(body=body)
    header = list(module.header)
    if index < len(body):
        following = body[index]
        moved: list[cst.EmptyLine] = []
        if index == 0:
            split = comment_block_start(header)
            header, moved = header[:split], header[split:]
        lines = [*moved, *following.leading_lines]
        blank = 0
        while blank < len(lines) and lines[blank].comment is None:
            blank += 1
        statement = statement.with_changes(leading_lines=lines[:blank])
        body[index] = following.with_changes(leading_lines=[cst.EmptyLine(), *lines[blank:]])
    elif start:
        statement = statement.with_changes(leading_lines=[cst.EmptyLine()])
    # A file without statements has no trailing newline to keep; give the import one.
    newline = module.has_trailing_newline or not body
    body.insert(index, statement)
    return module.with_changes(header=header, body=body, has_trailing_newline=newline)


def _replaced(
    body: Sequence[cst.BaseStatement], index: int, statement: cst.BaseStatement
) -> list[cst.BaseStatement]:
    return [statement if i == index else item for i, item in enumerate(body)]
