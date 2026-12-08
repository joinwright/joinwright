"""The Python edit backend, built on libcst so comments and formatting are preserved."""

import ast
import re
from collections.abc import Sequence
from typing import Literal

import libcst as cst
from libcst.helpers import get_full_name_for_node

from joinwright.errors import ParseError, UnsupportedOperationError
from joinwright.ops.python import AddImport
from joinwright.plan import Operation

__all__ = ["PythonBackend"]

_PARSER_PREFIX = re.compile(r"^\w+ error: (?:error at \d+:\d+: )?")


class PythonBackend:
    """Applies the operations in :mod:`joinwright.ops.python` to ``.py`` and ``.pyi`` files."""

    name = "python"
    extensions = (".py", ".pyi")

    def supports(self, op: Operation) -> bool:
        """Return whether ``op`` is a Python operation this backend implements."""
        return isinstance(op, AddImport)

    def validate(self, source: str, path: str) -> None:
        """Check that ``source`` parses as Python.

        Raises:
            ParseError: naming ``path`` and the line and column of the problem.
        """
        parse(source, path)

    def apply(self, source: str, op: Operation) -> str:
        """Return ``source`` with ``op`` applied.

        Raises:
            ParseError: if ``source`` isn't valid Python.
            UnsupportedOperationError: if ``op`` isn't a Python operation.
        """
        # libcst drops a byte order mark; keep it.
        bom = "\ufeff" if source.startswith("\ufeff") else ""
        module = parse(source, op.path)
        match op:
            case AddImport():
                module = add_import(module, op)
            case _:
                raise UnsupportedOperationError(
                    f"the python backend has no handler for {type(op).__name__}"
                )
        return bom + module.code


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
    """Return ``module`` with the import ``op`` describes, unless it's already there."""
    present = _bindings(module.body)
    if not op.names:
        name, alias = op.module_name, op.module_alias
        if ("import", name, _alias(name, alias)) in present:
            return module
        return _insert_import(module, _simple_statement(str(op)))
    missing = [
        (name, alias)
        for name, alias in op.aliased_names
        if ("from", op.module_name, name, _alias(name, alias)) not in present
    ]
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
    for name, alias in names:
        aliases = _append_alias(node, aliases, _import_alias(name, alias))
    return node.with_changes(names=aliases)


def _import_alias(name: str, alias: str | None) -> cst.ImportAlias:
    asname = None if alias is None else cst.AsName(name=cst.Name(alias))
    return cst.ImportAlias(name=cst.Name(name), asname=asname)


def _append_alias(
    node: cst.ImportFrom, aliases: list[cst.ImportAlias], new: cst.ImportAlias
) -> list[cst.ImportAlias]:
    *rest, last = aliases
    space = cst.SimpleWhitespace(" ")
    if isinstance(last.comma, cst.Comma):
        trailing = last.comma
        after = trailing.whitespace_after
        if isinstance(after, cst.ParenthesizedWhitespace):
            # One name per line, with a trailing comma: the old last name keeps its comma
            # (and comment) but gets the indentation of the names; the new one closes.
            indent = _name_indent(node, rest)
            last = last.with_changes(
                comma=trailing.with_changes(whitespace_after=after.with_changes(last_line=indent))
            )
            closing = cst.ParenthesizedWhitespace(
                first_line=cst.TrailingWhitespace(),
                indent=after.indent,
                last_line=after.last_line,
            )
            new = new.with_changes(comma=cst.Comma(whitespace_after=closing))
        else:
            last = last.with_changes(comma=cst.Comma(whitespace_after=space))
            new = new.with_changes(comma=trailing)
        return [*rest, last, new]
    separator = cst.Comma(whitespace_after=space)
    previous = _name_break(node, rest)
    if previous is not None:
        # One name per line: keep the line break and indentation, not a comment after it.
        separator = cst.Comma(
            whitespace_after=previous.with_changes(first_line=cst.TrailingWhitespace())
        )
    return [*rest, last.with_changes(comma=separator), new]


def _name_break(
    node: cst.ImportFrom, rest: list[cst.ImportAlias]
) -> cst.ParenthesizedWhitespace | None:
    """The line break before the last name, if the names are on separate lines."""
    if rest:
        comma = rest[-1].comma
        after = comma.whitespace_after if isinstance(comma, cst.Comma) else None
    else:
        after = node.lpar.whitespace_after if node.lpar is not None else None
    return after if isinstance(after, cst.ParenthesizedWhitespace) else None


def _name_indent(node: cst.ImportFrom, rest: list[cst.ImportAlias]) -> cst.SimpleWhitespace:
    previous = _name_break(node, rest)
    return previous.last_line if previous is not None else cst.SimpleWhitespace("    ")


def _insert_import(
    module: cst.Module, statement: cst.SimpleStatementLine, *, first: bool = False
) -> cst.Module:
    """Insert an import statement after the imports at the top of ``module``.

    With ``first``, insert it before them instead, directly after the docstring.
    """
    body = list(module.body)
    start = 1 if body and _is_docstring(body[0]) else 0
    index = start
    while not first and index < len(body) and _is_import(body[index]):
        index += 1
    if index > start:  # after the last import at the top: no blank lines needed
        body.insert(index, statement)
        return module.with_changes(body=body)
    header = list(module.header)
    if index < len(body):
        following = body[index]
        moved: list[cst.EmptyLine] = []
        if index == 0:
            # libcst puts all comments before the first statement in the module header;
            # the block of comments right above the statement belongs to the statement.
            split = _comment_block_start(header)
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


def _comment_block_start(header: list[cst.EmptyLine]) -> int:
    """Index where the comments directly above the first statement start in ``header``.

    Comments after the last blank line, except a shebang or encoding line.
    """
    split = len(header)
    while split > 0 and header[split - 1].comment is not None:
        split -= 1
    while split < len(header) and _is_special_comment(header[split]):
        split += 1
    return split


def _is_special_comment(line: cst.EmptyLine) -> bool:
    comment = line.comment.value if line.comment else ""
    return comment.startswith("#!") or re.match(r"#.*coding[:=]", comment) is not None


def _is_docstring(statement: cst.BaseStatement) -> bool:
    return (
        isinstance(statement, cst.SimpleStatementLine)
        and len(statement.body) == 1
        and isinstance(statement.body[0], cst.Expr)
        and isinstance(statement.body[0].value, (cst.SimpleString, cst.ConcatenatedString))
    )


def _is_import(statement: cst.BaseStatement) -> bool:
    return isinstance(statement, cst.SimpleStatementLine) and all(
        isinstance(small, (cst.Import, cst.ImportFrom)) for small in statement.body
    )


def _replaced(
    body: Sequence[cst.BaseStatement], index: int, statement: cst.BaseStatement
) -> list[cst.BaseStatement]:
    return [statement if i == index else item for i, item in enumerate(body)]
