"""Removing what an edit put in a Python file (ADR-0032).

The text is cut, not written anew, so every other line stays as it is. The syntax tree of the
result is then compared with the one it should have.
"""

import ast
import io
import re
import tokenize
from collections import Counter
from collections.abc import Sequence

import libcst as cst
from libcst.metadata import MetadataWrapper, PositionProvider

from joinwright._plan import Operation
from joinwright.anchors import Class, Function, Module, Variable
from joinwright.anchors import Statement as StatementAnchor
from joinwright.backends._comments import key
from joinwright.backends._cst_layout import Statement as Stmt
from joinwright.backends._cst_layout import is_definition
from joinwright.backends._cutting import cut_item, cut_lines, cut_only, own_comments, split_lines
from joinwright.backends._python_code import Finder, expression, parse_code, parse_expression, units
from joinwright.errors import ConflictError
from joinwright.ops._code import AppendToList, InsertInto
from joinwright.ops._imports import AddImport

__all__ = [
    "block_at",
    "check_comments",
    "comments_above",
    "comments_in",
    "lines_of",
    "locate",
    "remove",
]

_SHARED = "it shares a line with other code"
_QUIRK = "joinwright can't remove it without changing the code around it"


def remove(source: str, module: cst.Module, op: Operation) -> str:
    """Return ``source``, the text of ``module``, without what ``op`` put there.

    ``source`` has no byte order mark, and ``op`` is there as it was made.

    Raises:
        ConflictError: with the reason, if it has to stay.
    """
    match op:
        case AddImport():
            return _remove_import(source, op)
        case InsertInto():
            return _remove_code(source, module, op)
        case _:
            assert isinstance(op, AppendToList)
            return _remove_element(source, module, op)


def _checked(result: str, expected: ast.Module) -> str:
    try:
        same = ast.dump(ast.parse(result)) == ast.dump(expected)
    except SyntaxError:
        same = False
    if not same:
        raise ConflictError(_QUIRK)
    return result


# --- imports ---------------------------------------------------------------------------


def _remove_import(source: str, op: AddImport) -> str:
    """Remove the one name ``op`` imports, from every import at the top level that has it."""
    if op.module_name == "__future__":
        raise ConflictError(f"{op.path} may rely on it")
    while (found := _find_import(ast.parse(source), op)) is not None:
        tree, index, number = found
        node = tree.body[index]
        assert isinstance(node, ast.Import | ast.ImportFrom)
        lines = split_lines(source)
        if len(node.names) == 1:
            start, end = node.lineno - 1, node.end_lineno or node.lineno
            _check_alone(tree.body, index)
            result = "".join(cut_lines(lines, start, end))
            del tree.body[index]
        else:
            offsets = _Offsets(source)
            spans = [offsets.span(alias) for alias in node.names]
            result = cut_item(source, spans, number)
            del node.names[number]
        source = _checked(result, tree)
    return source


def _find_import(tree: ast.Module, op: AddImport) -> tuple[ast.Module, int, int] | None:
    """The statement and the name in it that import what ``op`` does."""
    name, alias = op.aliased_names[0] if op.names else (op.module_name, op.module_alias)
    for index, node in enumerate(tree.body):
        if isinstance(node, ast.ImportFrom) and op.names:
            same = "." * node.level + (node.module or "") == op.module_name
        else:
            same = isinstance(node, ast.Import) and not op.names
        if not same:
            continue
        for number, item in enumerate(node.names):  # type: ignore[attr-defined]
            if item.name == name and (item.asname or item.name) == (alias or name):
                return tree, index, number
    return None


def _check_alone(body: Sequence[ast.stmt], index: int) -> None:
    node = body[index]
    beside = [*body[max(index - 1, 0) : index], *body[index + 1 : index + 2]]
    if any(n.end_lineno == node.lineno or n.lineno == node.end_lineno for n in beside):
        raise ConflictError(_SHARED)


class _Offsets:
    """Where nodes are in the text, whose positions count lines from 1 and bytes from 0."""

    def __init__(self, source: str) -> None:
        self._lines = split_lines(source)
        self.starts = [0]
        for line in self._lines:
            self.starts.append(self.starts[-1] + len(line))

    def span(self, node: ast.alias | ast.expr) -> tuple[int, int]:
        return (
            self._offset(node.lineno, node.col_offset),
            self._offset(node.end_lineno or node.lineno, node.end_col_offset or 0),
        )

    def _offset(self, line: int, column: int) -> int:
        before = self._lines[line - 1].encode()[:column].decode()
        return self.starts[line - 1] + len(before)


# --- statements ------------------------------------------------------------------------


def _remove_code(source: str, module: cst.Module, op: InsertInto) -> str:
    path, body, snippet, (first, last) = locate(module, op)
    found = body[first : last + 1]
    check_comments(found, snippet)
    positions = MetadataWrapper(module, unsafe_skip_copy=True).resolve(PositionProvider)
    if found[0] not in positions:  # class A: x = 1
        raise ConflictError(_SHARED)

    def line(node: cst.CSTNode) -> int:
        return positions[node].start.line - 1

    decorators = found[0].decorators if isinstance(found[0], cst.FunctionDef | cst.ClassDef) else ()
    start = line(decorators[0] if decorators else found[0])
    end = _last_line(ast.parse(source), positions[found[-1]].start.line)
    lines = split_lines(source)
    start = own_comments(lines, start, comments_above(snippet[0]))
    previous = body[first - 1] if first else None
    following = body[last + 1] if last + 1 < len(body) else None
    apart = _spaced(previous, found[0]) or _spaced(found[-1], following)
    expected = ast.parse(source)
    block = block_at(expected, module, path)
    del block[first_unit(body, first) : first_unit(body, last + 1)]
    if path and first == 0 and last == len(body) - 1:
        block.append(ast.Pass())
        text = lines[start]
        indent = text[: len(text) - len(text.lstrip())]
        return _checked("".join([*lines[:start], f"{indent}pass\n", *lines[end:]]), expected)
    result = cut_lines(
        lines,
        start,
        end,
        first=bool(path) and first == 0,
        spaced=apart and not _spaced(previous, following),
    )
    return _checked("".join(result), expected)


def locate(
    module: cst.Module, op: InsertInto
) -> tuple[tuple[int, ...], Sequence[Stmt], list[Stmt], tuple[int, int]]:
    """The path of the body that ``op`` put its code in, the body, the code, and the first and
    last statement of the body that are the code.

    Raises:
        ConflictError: if it isn't on lines of its own.
    """
    label = f"InsertInto {op.path!r}"
    finder = Finder(module, label)
    anchor = op.anchor
    if op.position in ("start", "end"):
        assert isinstance(anchor, Module | Class | Function)
        path = () if isinstance(anchor, Module) else finder.container(anchor)
    else:
        assert isinstance(anchor, Class | Function | Variable | StatementAnchor)
        path = finder.container(anchor.within)
    body = finder.body(path)
    snippet = parse_code(op.code, f"{label}: code")
    return path, body, snippet, _find(body, snippet, from_end=op.position in ("end", "after"))


def _spaced(one: Stmt | None, other: Stmt | None) -> bool:
    """Whether there are blank lines between two statements."""
    return one is not None and other is not None and (is_definition(one) or is_definition(other))


def _find(body: Sequence[Stmt], snippet: Sequence[Stmt], *, from_end: bool) -> tuple[int, int]:
    """The first and last statement of ``body`` that ``snippet`` is, which has whole lines."""
    haystack, needle = units(body), [unit for _, unit in units(snippet)]
    starts: Sequence[int] = range(len(haystack) - len(needle) + 1)
    for i in reversed(starts) if from_end else starts:
        part = haystack[i : i + len(needle)]
        if [unit for _, unit in part] == needle:
            first, last = part[0][0], part[-1][0]
            if sum(first <= index <= last for index, _ in haystack) != len(needle):
                raise ConflictError(_SHARED)
            return first, last
    raise ConflictError(_QUIRK)  # pragma: no cover - apply() has found it there


def first_unit(body: Sequence[Stmt], index: int) -> int:
    """Where the statement at ``index`` is among ast's, which splits ``a = 1; b = 2``."""
    return sum(position < index for position, _ in units(body))


def block_at(tree: ast.Module, module: cst.Module, path: Sequence[int]) -> list[ast.stmt]:
    """The body of the definition at ``path`` in libcst's tree, in ast's."""
    block, body = tree.body, Finder(module, "").body(())
    for depth, index in enumerate(path, start=1):
        node = block[first_unit(body, index)]
        assert isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        block, body = node.body, Finder(module, "").body(tuple(path[:depth]))
    return block


def _last_line(tree: ast.Module, line: int) -> int:
    """The last line of the statement that starts on ``line``, or whose ``def`` is there."""
    return max(
        node.end_lineno or line
        for node in ast.walk(tree)
        if isinstance(node, ast.stmt) and node.lineno == line
    )


def check_comments(found: Sequence[Stmt], snippet: Sequence[Stmt]) -> None:
    """Check that no comment was added inside the code. One at the end of a line goes with it.

    Raises:
        ConflictError: if there is one.
    """
    there, ours = (
        Counter(
            key(comment)
            for number, statement in enumerate(statements)
            for _, comment in comments_in(
                statement.with_changes(leading_lines=()) if number == 0 else statement
            )
        )
        for statements in (found, snippet)
    )
    if there - ours:
        raise ConflictError("it has comments that joinwright didn't write")


def lines_of(statement: Stmt) -> list[str]:
    """The lines of a statement, as the tokenizer counts them.

    Unlike for ``str.splitlines()``, a form feed or U+2028 in a string doesn't end one. A ``\\r``
    does, also in a string, where Python reads it as ``\\n``.
    """
    return re.split(r"\r\n?|\n", cst.Module(body=[statement]).code)


def comments_in(statement: Stmt) -> list[tuple[int, str]]:
    """The comments of a statement, each with its index in :func:`lines_of`, without the one at the
    end of a simple statement."""
    if isinstance(statement, cst.SimpleStatementLine):
        statement = statement.with_changes(trailing_whitespace=cst.TrailingWhitespace())
    tokens = tokenize.generate_tokens(io.StringIO("\n".join(lines_of(statement))).readline)
    return [(t.start[0] - 1, t.string) for t in tokens if t.type == tokenize.COMMENT]


def comments_above(statement: Stmt) -> list[str]:
    return [line.comment.value if line.comment else "" for line in statement.leading_lines]


# --- lists -----------------------------------------------------------------------------


def _remove_element(source: str, module: cst.Module, op: AppendToList) -> str:
    label = f"AppendToList {op.path!r}"
    value = Finder(module, label).assigned(op.anchor)
    assert isinstance(value, cst.List | cst.Tuple)  # apply() has found the element in it
    wanted = expression(parse_expression(op.value, f"{label}: value"))
    matches = [
        index
        for index, element in enumerate(value.elements)
        if isinstance(element, cst.Element) and expression(element.value) == wanted
    ]
    index = matches[-1]
    positions = MetadataWrapper(module, unsafe_skip_copy=True).resolve(PositionProvider)
    offsets = _Offsets(source)
    place = positions[value.elements[0].value].start
    at = offsets.starts[place.line - 1] + place.column
    tree = ast.parse(source)
    code = expression(value)
    # ast says where each element is with its parentheses, and libcst without.
    node = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.List | ast.Tuple)
        and _dump(node) == code
        and offsets.span(node.elts[0])[0] <= at < offsets.span(node.elts[0])[1]
    )
    spans = [offsets.span(element) for element in node.elts]
    if len(spans) > 1:
        result = cut_item(source, spans, index)
        if isinstance(value, cst.Tuple) and len(spans) == 2:
            keeps = spans[0] if index else (spans[0][0], spans[0][0] + spans[1][1] - spans[1][0])
            if not re.match(r"[ \t]*,", result[keeps[1] :]):  # (a) isn't a tuple
                result = result[: keeps[1]] + "," + result[keeps[1] :]
    else:
        result = cut_only(source, spans[0])
    del node.elts[index]
    return _checked(result, tree)


def _dump(node: ast.List | ast.Tuple) -> str:
    return ast.dump(ast.Expression(node))
