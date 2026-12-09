"""Anchors, InsertInto and AppendToList for the Python backend (ADR-0015).

What anchors mean in Python:

- ``Module()``: the file. Its "start" is after the docstring and the imports at the top.
- ``Class(name)``: a ``class name`` statement directly in the module or ``within`` body.
- ``Function(name)``: a ``def`` or ``async def``, decorated or not, likewise.
- ``Variable(name)``: an assignment ``name = ...`` or ``name: T = ...`` (also one of
  several targets, ``a = name = ...``), likewise.
- ``Statement(code)``: a statement equal to ``code`` by its syntax tree (the ``ast``
  module's), so layout, comments and quote style don't matter. One of several statements
  on a line (``a = 1; b = 2``) matches, and stands for the line.

"start" of a class or function body is after its docstring. A body that is only ``pass``
or ``...`` is replaced.
"""

import ast
import difflib
import textwrap
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal, cast

import libcst as cst
from libcst.metadata import MetadataWrapper, PositionProvider

from joinwright.anchors import Anchor, Class, Function, Module, Statement, Variable
from joinwright.backends._cst_layout import (
    Statement as Stmt,
)
from joinwright.backends._cst_layout import (
    append_item,
    is_definition,
    is_docstring,
    is_import,
    splice,
)
from joinwright.errors import (
    AmbiguousAnchorError,
    AnchorError,
    AnchorNotFoundError,
    ConflictError,
    PlanError,
)
from joinwright.ops.code import AppendToList, InsertInto

__all__ = ["append_to_list", "insert_into", "supports_anchor"]

_KINDS = {Class: "class", Function: "function", Variable: "variable", Statement: "statement"}
_PLURAL = {"class": "classes", "function": "functions", "variable": "variables"}


def supports_anchor(anchor: Anchor) -> bool:
    """Whether the Python backend knows ``anchor`` and the anchors it's ``within``."""
    if isinstance(anchor, Module):
        return True
    if isinstance(anchor, (Class, Function, Variable, Statement)):
        return anchor.within is None or supports_anchor(anchor.within)
    return False


# --- finding anchors -------------------------------------------------------------------

type _Path = tuple[int, ...]
"""Indices from the module body down to a class or function: its place in the tree."""


@dataclass(frozen=True)
class _Finder:
    module: cst.Module
    op: str  # e.g. "InsertInto 'app/main.py'", for messages

    def body(self, path: _Path) -> Sequence[Stmt]:
        """The statements of the module (``()``) or of the definition at ``path``."""
        body: Sequence[Stmt] = self.module.body
        for index in path:
            body = _block(body[index])
        return body

    def container(self, anchor: Class | Function | None) -> _Path:
        """The path of the body that ``anchor`` names (``()`` for the module)."""
        if anchor is None:
            return ()
        parent = self.container(anchor.within)
        return (*parent, self.find(anchor, parent))

    def find(self, anchor: Class | Function | Variable | Statement, parent: _Path) -> int:
        """The index of the one statement in the body at ``parent`` matching ``anchor``."""
        body = self.body(parent)
        # describe() names the within anchor; say so when it's the module.
        shown = anchor.describe() + (" in the module" if anchor.within is None else "")
        if isinstance(anchor, Statement):
            wanted = _units(_parse_code(anchor.code, f"{self.op}: Statement code"))
            if len(wanted) != 1:
                raise PlanError(
                    f"{self.op}: Statement anchor must be one statement, not {len(wanted)}:"
                    f" {anchor.code!r}"
                )
            matches = sorted({i for i, unit in _units(body) if unit == wanted[0][1]})
        else:
            kind = _KINDS[type(anchor)]
            matches = [i for i, s in enumerate(body) if anchor.name in _names(s, kind)]
        if len(matches) == 1:
            return matches[0]
        if matches:
            lines = [self._line(body[i]) for i in matches]
            listed = ", ".join(lines[:-1]) + f" and {lines[-1]}"
            raise AmbiguousAnchorError(
                f"{self.op}: {len(matches)} statements match {shown} (lines {listed});"
                " joinwright won't guess which one",
                hint="Make the anchor more specific, e.g. with within=.",
            )
        raise AnchorNotFoundError(f"{self.op}: no {shown}{_nearby(anchor, body)}")

    def _line(self, node: Stmt) -> str:
        # Only called for statements of an indented body or the module, which are in the
        # tree; a one-line body (class A: x = 1) has one line, so it can't be ambiguous.
        positions = MetadataWrapper(self.module, unsafe_skip_copy=True).resolve(PositionProvider)
        return str(positions[node].start.line)


def _nearby(anchor: Class | Function | Variable | Statement, body: Sequence[Stmt]) -> str:
    """What's there instead of ``anchor``: a close match, or what is there."""
    if isinstance(anchor, Statement):
        options = [_one_line(s) for s in body]
        close = difflib.get_close_matches(anchor.code.strip(), options, n=1, cutoff=0.6)
        return f"; did you mean {close[0]!r}?" if close else ""
    kind = _KINDS[type(anchor)]
    names = [name for s in body for name in _names(s, kind)]
    close = difflib.get_close_matches(anchor.name, names, n=1)
    if close:
        return f"; did you mean {close[0]!r}?"
    for other in ("class", "function", "variable"):
        if other != kind and any(anchor.name in _names(s, other) for s in body):
            return f" ({anchor.name!r} is a {other} there)"
    if names:
        return f" ({_PLURAL[kind]} there: {', '.join(sorted(set(names))[:10])})"
    return f" (there are no {_PLURAL[kind]} there)"


def _block(statement: Stmt) -> Sequence[Stmt]:
    if isinstance(statement, (cst.ClassDef, cst.FunctionDef)):
        block = statement.body
        if isinstance(block, cst.IndentedBlock):
            return cast(Sequence[Stmt], block.body)
        assert isinstance(block, cst.SimpleStatementSuite)  # class A: pass
        return [cst.SimpleStatementLine(body=block.body)]
    raise AssertionError(f"not a definition: {statement!r}")  # pragma: no cover


def _names(statement: Stmt, kind: str) -> list[str]:
    """The names ``statement`` defines of ``kind``: class, function or variable."""
    if kind == "class" and isinstance(statement, cst.ClassDef):
        return [statement.name.value]
    if kind == "function" and isinstance(statement, cst.FunctionDef):
        return [statement.name.value]
    if kind == "variable" and isinstance(statement, cst.SimpleStatementLine):
        names = []
        for small in statement.body:
            if isinstance(small, cst.Assign):
                names += [t.target.value for t in small.targets if isinstance(t.target, cst.Name)]
            elif isinstance(small, cst.AnnAssign) and isinstance(small.target, cst.Name):
                names.append(small.target.value)
        return names
    return []


def _one_line(statement: Stmt) -> str:
    """The first line of ``statement``, without comments, for suggestions."""
    if isinstance(statement, cst.SimpleStatementLine):
        statement = statement.with_changes(trailing_whitespace=cst.TrailingWhitespace())
    code = cst.Module(body=[statement.with_changes(leading_lines=())]).code.strip()
    return code.splitlines()[0] if code else ""


# --- comparing code by meaning ---------------------------------------------------------


def _units(body: Sequence[Stmt]) -> list[tuple[int, str]]:
    """Each statement of ``body`` as ``(index in body, normalized code)``.

    A line with several statements (``a = 1; b = 2``) gives one unit per statement.
    """
    units = []
    for index, statement in enumerate(body):
        if isinstance(statement, cst.SimpleStatementLine):
            parts: list[Stmt] = [cst.SimpleStatementLine(body=[small]) for small in statement.body]
        else:
            parts = [statement]
        units += [(index, _normalized(part)) for part in parts]
    return units


def _normalized(statement: Stmt) -> str:
    code = cst.Module(body=[statement]).code
    try:
        return ast.dump(ast.parse(code))
    except SyntaxError:  # pragma: no cover - libcst parsed it; ast should too
        return code


def _contains(body: Sequence[Stmt], snippet: Sequence[Stmt]) -> bool:
    haystack = [unit for _, unit in _units(body)]
    needle = [unit for _, unit in _units(snippet)]
    return any(
        haystack[i : i + len(needle)] == needle for i in range(len(haystack) - len(needle) + 1)
    )


def _parse_code(code: str, what: str) -> list[Stmt]:
    """Parse statements; comments before the first one stay with it."""
    source = textwrap.dedent(code).strip("\n") + "\n"
    try:
        module = cst.parse_module(source)
    except cst.ParserSyntaxError:
        try:
            ast.parse(source)
        except SyntaxError as syntax:
            raise PlanError(
                f"{what} isn't valid Python: line {syntax.lineno}, column {syntax.offset}:"
                f" {syntax.msg}"
            ) from None
        raise PlanError(f"{what} uses syntax libcst can't parse") from None  # pragma: no cover
    body = list(module.body)
    if not body:
        raise PlanError(f"{what} has no statements, only comments: {code!r}")
    body[0] = body[0].with_changes(leading_lines=[*module.header, *body[0].leading_lines])
    return body


# --- rebuilding the tree ---------------------------------------------------------------


def _replace_body(
    module: cst.Module, path: _Path, change: Callable[[Sequence[Stmt]], Sequence[Stmt]]
) -> cst.Module:
    """Return ``module`` with the body at ``path`` replaced by ``change(body)``."""
    if not path:
        return module.with_changes(body=change(module.body))

    def rebuild(body: Sequence[Stmt], path: _Path) -> list[Stmt]:
        index, rest = path[0], path[1:]
        node = body[index]
        assert isinstance(node, (cst.ClassDef, cst.FunctionDef))
        inner = _block(node)
        new_inner = rebuild(inner, rest) if rest else list(change(inner))
        if isinstance(node.body, cst.IndentedBlock):
            block = node.body.with_changes(body=new_inner)
        else:
            assert isinstance(node.body, cst.SimpleStatementSuite)
            block = cst.IndentedBlock(body=new_inner, header=node.body.trailing_whitespace)
        return [*body[:index], node.with_changes(body=block), *body[index + 1 :]]

    return module.with_changes(body=rebuild(module.body, path))


# --- InsertInto ------------------------------------------------------------------------


def insert_into(module: cst.Module, op: InsertInto) -> cst.Module:
    """Return ``module`` with ``op.code`` inserted, unless it's already there."""
    label = f"InsertInto {op.path!r}"
    finder = _Finder(module, label)
    anchor = op.anchor
    if op.position in ("start", "end"):
        assert isinstance(anchor, (Module, Class, Function))
        path = () if isinstance(anchor, Module) else finder.container(anchor)
        target = anchor
    else:
        assert isinstance(anchor, (Class, Function, Variable, Statement))
        path = finder.container(anchor.within)
        target = anchor.within or Module()
    body = finder.body(path)
    snippet = _parse_code(op.code, f"{label}: code")
    if _contains(body, snippet):
        return module
    where = target.describe()
    defined = {name for s in body for k in ("class", "function") for name in _names(s, k)}
    if op.replace and len(snippet) == 1 and _definition(snippet[0]) in defined:
        return _replace_body(module, path, lambda body: _replaced(body, snippet[0]))
    for statement in snippet:
        if is_definition(statement):
            assert isinstance(statement, (cst.ClassDef, cst.FunctionDef))
            name = statement.name.value
            if name in defined:
                raise ConflictError(
                    f"{label}: {where} already defines {name!r}, differently from the code to"
                    " insert, and joinwright won't add a second definition.",
                    hint=f"Rename or remove the existing {name!r} in {op.path} and run again.",
                )
    if op.position == "start":
        index = _start(body, module_level=not path)
    elif op.position == "end":
        index = len(body)
    else:
        assert isinstance(anchor, (Class, Function, Variable, Statement))
        found = finder.find(anchor, path)
        index = found if op.position == "before" else found + 1
    attach: Literal["previous", "following"] = (
        "following" if op.position in ("start", "before") else "previous"
    )
    blank_lines = 2 if not path else 1

    def change(body: Sequence[Stmt]) -> list[Stmt]:
        if path and len(body) == 1 and _is_pass(body[0]):
            return [snippet[0].with_changes(leading_lines=()), *snippet[1:]]
        return splice(body, index, snippet, blank_lines=blank_lines, attach=attach)

    result = _replace_body(module, path, change)
    return result.with_changes(has_trailing_newline=module.has_trailing_newline or not module.body)


def _definition(statement: Stmt) -> str | None:
    if isinstance(statement, (cst.ClassDef, cst.FunctionDef)):
        return statement.name.value
    return None


def _replaced(body: Sequence[Stmt], new: Stmt) -> list[Stmt]:
    """``body`` with the definition of ``new``'s name replaced by ``new``, in its place."""
    name = _definition(new)
    index = next(i for i, statement in enumerate(body) if _definition(statement) == name)
    new = new.with_changes(leading_lines=body[index].leading_lines)
    return [*body[:index], new, *body[index + 1 :]]


def identity(op: InsertInto) -> str | None:
    """``"function 'name'"`` or ``"class 'Name'"`` if ``op`` inserts one definition."""
    snippet = _parse_code(op.code, f"InsertInto {op.path!r}: code")
    if len(snippet) != 1 or (name := _definition(snippet[0])) is None:
        return None
    return f"{'class' if isinstance(snippet[0], cst.ClassDef) else 'function'} {name!r}"


def _start(body: Sequence[Stmt], *, module_level: bool) -> int:
    index = 1 if body and is_docstring(body[0]) else 0
    while module_level and index < len(body) and is_import(body[index]):
        index += 1
    return index


def _is_pass(statement: Stmt) -> bool:
    """Whether ``statement`` is ``pass`` or ``...``, a placeholder body."""
    if not isinstance(statement, cst.SimpleStatementLine) or len(statement.body) != 1:
        return False
    small = statement.body[0]
    return isinstance(small, cst.Pass) or (
        isinstance(small, cst.Expr) and isinstance(small.value, cst.Ellipsis)
    )


# --- AppendToList ----------------------------------------------------------------------


def append_to_list(module: cst.Module, op: AppendToList) -> cst.Module:
    """Return ``module`` with ``op.value`` appended to the list, unless it's there."""
    label = f"AppendToList {op.path!r}"
    finder = _Finder(module, label)
    path = finder.container(op.anchor.within)
    index = finder.find(op.anchor, path)
    line = finder.body(path)[index]
    assert isinstance(line, cst.SimpleStatementLine)
    small = next(s for s in line.body if op.anchor.name in _names(_line_of(s), "variable"))
    assert isinstance(small, (cst.Assign, cst.AnnAssign))
    value = small.value
    if not isinstance(value, (cst.List, cst.Tuple)):
        found = "no value" if value is None else f"a {type(value).__name__} expression"
        raise AnchorError(
            f"{label}: {op.anchor.describe()} is assigned {found}, not a list or tuple literal"
        )
    new = _parse_expression(op.value, f"{label}: value")
    wanted = _expression(new)
    if any(
        isinstance(element, cst.Element) and _expression(element.value) == wanted
        for element in value.elements
    ):
        return module
    new_small = small.with_changes(value=_appended(value, cst.Element(value=new)))
    new_line = line.with_changes(body=[new_small if s is small else s for s in line.body])
    return _replace_body(
        module, path, lambda body: [new_line if i == index else s for i, s in enumerate(body)]
    )


def _line_of(small: cst.BaseSmallStatement) -> cst.SimpleStatementLine:
    return cst.SimpleStatementLine(body=[small])


def _appended(value: cst.List | cst.Tuple, new: cst.Element) -> cst.List | cst.Tuple:
    elements = list(value.elements)
    if not elements:
        return _first_element(value, new)
    single = isinstance(value, cst.Tuple) and len(elements) == 1
    if isinstance(value, cst.List):
        items, closing = append_item(
            elements,
            new,
            value.lbracket.whitespace_after,
            value.rbracket.whitespace_before,
            single_tuple=single,
        )
        assert closing is not None
        return value.with_changes(
            elements=items, rbracket=value.rbracket.with_changes(whitespace_before=closing)
        )
    if not value.lpar:  # a, b
        items, _ = append_item(elements, new, None, None, single_tuple=single)
        return value.with_changes(elements=items)
    items, closing = append_item(
        elements,
        new,
        value.lpar[0].whitespace_after,
        value.rpar[-1].whitespace_before,
        single_tuple=single,
    )
    assert closing is not None
    rpar = [*value.rpar[:-1], value.rpar[-1].with_changes(whitespace_before=closing)]
    return value.with_changes(elements=items, rpar=rpar)


def _first_element(value: cst.List | cst.Tuple, new: cst.Element) -> cst.List | cst.Tuple:
    """Put ``new`` in an empty list or tuple: ``[]`` or ``[`` and ``]`` on separate lines."""
    opening: cst.BaseParenthesizableWhitespace | None
    if isinstance(value, cst.List):
        opening = value.lbracket.whitespace_after
    else:
        opening = value.lpar[0].whitespace_after if value.lpar else None
    if not isinstance(opening, cst.ParenthesizedWhitespace):
        # One line: [] -> [new], () -> (new,), since a one-element tuple needs its comma.
        comma = cst.Comma() if isinstance(value, cst.Tuple) else cst.MaybeSentinel.DEFAULT
        return value.with_changes(elements=[new.with_changes(comma=comma)])
    # On separate lines: the new element goes on its own line, indented like a comment
    # there (or four spaces), with a trailing comma; the closing bracket stays on its own.
    comments = [line for line in opening.empty_lines if line.comment is not None]
    indent = comments[-1].whitespace if comments else cst.SimpleWhitespace("    ")
    closing = cst.ParenthesizedWhitespace(
        first_line=cst.TrailingWhitespace(), indent=opening.indent, last_line=opening.last_line
    )
    element = new.with_changes(comma=cst.Comma(whitespace_after=closing))
    opened = opening.with_changes(last_line=indent)
    if isinstance(value, cst.List):
        return value.with_changes(
            elements=[element], lbracket=value.lbracket.with_changes(whitespace_after=opened)
        )
    lpar = [value.lpar[0].with_changes(whitespace_after=opened), *value.lpar[1:]]
    return value.with_changes(elements=[element], lpar=lpar)


def _parse_expression(code: str, what: str) -> cst.BaseExpression:
    source = textwrap.dedent(code).strip()
    try:
        return cst.parse_expression(source)
    except cst.ParserSyntaxError:
        try:
            ast.parse(source, mode="eval")
        except SyntaxError as syntax:
            raise PlanError(
                f"{what} isn't a valid Python expression: {syntax.msg}: {code!r}"
            ) from None
        raise PlanError(f"{what} uses syntax libcst can't parse") from None  # pragma: no cover


def _expression(node: cst.BaseExpression) -> str:
    code = cst.Module(body=[]).code_for_node(node)
    return ast.dump(ast.parse(f"({code})", mode="eval"))
