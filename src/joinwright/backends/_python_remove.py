"""Removing what an edit put in a Python file (ADR-0032).

The text is cut, not written anew, so every other line stays as it is. The syntax tree of the
result is then compared with the one it should have.
"""

import ast
import io
import re
import tokenize
from collections.abc import Iterator, Sequence

import libcst as cst
from libcst.metadata import CodeRange, MetadataWrapper, PositionProvider

from joinwright._plan import Operation
from joinwright.anchors import Class, Function, Module, Variable
from joinwright.anchors import Statement as StatementAnchor
from joinwright.backends._cst_layout import Statement as Stmt
from joinwright.backends._cst_layout import is_definition
from joinwright.backends._cutting import cut_item, cut_lines, cut_only, own_comments, split_lines
from joinwright.backends._python_code import Finder, expression, parse_code, parse_expression, units
from joinwright.errors import ConflictError
from joinwright.ops._code import AppendToList, InsertInto
from joinwright.ops._imports import AddImport

__all__ = ["remove"]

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
    while (found := _find_import(ast.parse(source), op)) is not None:
        tree, index, number = found
        node = tree.body[index]
        assert isinstance(node, ast.Import | ast.ImportFrom)
        _check_unused(source, tree, node.names[number], op)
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


def _check_unused(source: str, tree: ast.Module, alias: ast.alias, op: AddImport) -> None:
    """Check that nothing in the file needs the name that ``alias`` binds.

    Raises:
        ConflictError: if something does.
    """
    if op.module_name == "__future__":
        raise ConflictError(f"{op.path} may rely on it")
    name = alias.asname or alias.name.partition(".")[0]
    if name in _used_names(source, tree):
        raise ConflictError(f"{op.path} uses {name}")


def _used_names(source: str, tree: ast.Module) -> set[str]:
    names = set()
    quoted: list[ast.AST] = []  # where a string can name something
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
            if node.id == "__all__":
                quoted += [stmt for stmt in tree.body if node in ast.walk(stmt)]
        elif isinstance(node, ast.Global | ast.Nonlocal):
            names.update(node.names)
        elif isinstance(node, ast.arg | ast.AnnAssign) and node.annotation is not None:
            quoted.append(node.annotation)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.returns is not None:
            quoted.append(node.returns)
        elif isinstance(node, ast.Call) and _WITH_TYPES.fullmatch(ast.unparse(node.func)):
            quoted += [*node.args, *node.keywords]
    texts = [
        part.value
        for node in quoted
        for part in ast.walk(node)
        if isinstance(part, ast.Constant) and isinstance(part.value, str)
    ]
    for text in [*texts, *_TYPE_COMMENT.findall(source)]:
        names.update(re.findall(r"[^\W\d]\w*", text))
    return names


_WITH_TYPES = re.compile(r"(?:\w+\.)*(?:cast|TypeVar|NewType|ForwardRef|TypeAliasType)")
_TYPE_COMMENT = re.compile(r"#[ \t]*type:(.*)")


class _Offsets:
    """Where nodes are in the text, whose positions count lines from 1 and bytes from 0."""

    def __init__(self, source: str) -> None:
        self._lines = split_lines(source)
        self._starts = [0]
        for line in self._lines:
            self._starts.append(self._starts[-1] + len(line))

    def span(self, node: ast.alias) -> tuple[int, int]:
        return (
            self._offset(node.lineno, node.col_offset),
            self._offset(node.end_lineno or node.lineno, node.end_col_offset or 0),
        )

    def _offset(self, line: int, column: int) -> int:
        before = self._lines[line - 1].encode()[:column].decode()
        return self._starts[line - 1] + len(before)

    def characters(self, place: CodeRange) -> tuple[int, int]:
        """The same for a position of libcst's, which counts characters."""
        start, end = place.start, place.end
        return self._starts[start.line - 1] + start.column, self._starts[end.line - 1] + end.column


# --- statements ------------------------------------------------------------------------


def _remove_code(source: str, module: cst.Module, op: InsertInto) -> str:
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
    first, last = _find(body, snippet, from_end=op.position in ("end", "after"))
    found = body[first : last + 1]
    _check_comments(found, snippet)
    positions = MetadataWrapper(module, unsafe_skip_copy=True).resolve(PositionProvider)
    if found[0] not in positions:  # class A: x = 1
        raise ConflictError(_SHARED)

    def line(node: cst.CSTNode) -> int:
        return positions[node].start.line - 1

    decorators = found[0].decorators if isinstance(found[0], cst.FunctionDef | cst.ClassDef) else ()
    start = line(decorators[0] if decorators else found[0])
    end = _last_line(ast.parse(source), positions[found[-1]].start.line)
    lines = split_lines(source)
    start = own_comments(lines, start, _comments_above(snippet[0]))
    previous = body[first - 1] if first else None
    following = body[last + 1] if last + 1 < len(body) else None
    apart = _spaced(previous, found[0]) or _spaced(found[-1], following)
    expected = ast.parse(source)
    block = _block_at(expected, module, path)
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


def _block_at(tree: ast.Module, module: cst.Module, path: Sequence[int]) -> list[ast.stmt]:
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


def _check_comments(found: Sequence[Stmt], snippet: Sequence[Stmt]) -> None:
    """Check that no comment was added inside the code. One at the end of a line goes with it.

    Raises:
        ConflictError: if there is one.
    """

    def inside(statements: Sequence[Stmt]) -> list[str]:
        comments = []
        for number, statement in enumerate(statements):
            if number == 0:
                statement = statement.with_changes(leading_lines=())
            if isinstance(statement, cst.SimpleStatementLine):
                statement = statement.with_changes(trailing_whitespace=cst.TrailingWhitespace())
            code = cst.Module(body=[statement]).code
            tokens = tokenize.generate_tokens(io.StringIO(code).readline)
            comments += [token.string for token in tokens if token.type == tokenize.COMMENT]
        return comments

    ours = inside(snippet)
    if any(comment not in ours for comment in inside(found)):
        raise ConflictError("it has comments that joinwright didn't write")


def _comments_above(statement: Stmt) -> list[str]:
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
    spans = [offsets.characters(positions[element.value]) for element in value.elements]
    if len(spans) > 1:
        result = cut_item(source, spans, index)
        if isinstance(value, cst.Tuple) and len(spans) == 2:
            keeps = spans[0] if index else (spans[0][0], spans[0][0] + spans[1][1] - spans[1][0])
            if not re.match(r"[ \t]*,", result[keeps[1] :]):  # (a) isn't a tuple
                result = result[: keeps[1]] + "," + result[keeps[1] :]
    else:
        result = cut_only(source, spans[0])
    line = positions[value].start.line
    return _checked(result, _without_element(ast.parse(source), value, index, line))


def _without_element(
    tree: ast.Module, value: cst.List | cst.Tuple, index: int, line: int
) -> ast.Module:
    code = expression(value)
    for node in _sequences(tree):
        if node.lineno == line and _dump(node) == code:
            del node.elts[index]
            return tree
    raise ConflictError(_QUIRK)  # e.g. a tuple whose parentheses are on another line


def _sequences(tree: ast.Module) -> Iterator[ast.List | ast.Tuple]:
    for node in ast.walk(tree):
        if isinstance(node, ast.List | ast.Tuple):
            yield node


def _dump(node: ast.List | ast.Tuple) -> str:
    return ast.dump(ast.Expression(node))
