"""Replacing a Python statement or definition with a new version of it (ADR-0034, ADR-0037)."""

import ast
import textwrap
from collections.abc import Sequence

import libcst as cst

from joinwright.anchors import Class, Function, Module, Statement, Variable
from joinwright.backends._comments import Commented, Updated, compare, unknown
from joinwright.backends._cst_layout import Statement as Stmt
from joinwright.backends._cst_layout import is_definition
from joinwright.backends._python_code import Finder, definition, parse_code, replace_body, units
from joinwright.backends._python_remove import comments_above, comments_in, lines_of, locate
from joinwright.backends._python_uses import defined
from joinwright.errors import ConflictError, PlanError
from joinwright.ops._code import InsertInto

__all__ = ["replace", "same_code", "same_thing", "update"]


def same_thing(old: InsertInto, new: InsertInto) -> bool:
    """Whether both assign the same name, or call the same function about the same thing."""
    try:
        bodies = [ast.parse(textwrap.dedent(op.code)).body for op in (old, new)]
    except SyntaxError:  # recorded code that was changed by hand
        return False
    if any(len(body) != 1 for body in bodies):
        return False
    (one,), (other,) = bodies
    if isinstance(one, ast.Expr) and isinstance(other, ast.Expr):
        a, b = one.value, other.value
        if not isinstance(a, ast.Call) or not isinstance(b, ast.Call):
            return False
        if ast.dump(a.func) != ast.dump(b.func):
            return False
        if not (a.args or a.keywords) or not (b.args or b.keywords):
            return True
        shared = zip(a.args, b.args, strict=False)
        return bool(a.args and b.args) and all(ast.dump(x) == ast.dump(y) for x, y in shared)
    name = _assigned(one)
    return name is not None and name == _assigned(other)


def _assigned(node: ast.stmt) -> str | None:
    match node:
        case ast.Assign(targets=[ast.Name(id=name)]):
            return name
        case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr()):
            return name
    return None


def _check_order(below: Sequence[cst.CSTNode], new: InsertInto) -> None:
    """Check that ``new`` uses no name that the statements ``below`` it define.

    That's also if it's defined above too, as the old version of it may still be there.
    """
    try:
        names = set(defined(ast.parse(cst.Module(body=below).code).body))  # type: ignore[arg-type]
    except SyntaxError:  # it's newer than the Python that runs joinwright, though libcst reads it
        raise ConflictError("what's below it can't be checked") from None
    for node in ast.walk(ast.parse(textwrap.dedent(new.code))):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in names:
            raise ConflictError(f"it uses {node.id}, which is defined below it")


def replace(module: cst.Module, old: InsertInto, new: InsertInto) -> str:
    """The code of ``module`` with the statement ``new`` where ``old`` is.

    A comment that joinwright wrote with the old one goes with it, and any other stays.

    Raises:
        ConflictError: if the old one has comments in it, or shares a line with other code, or if
            the new one uses a name that's defined below it.
    """
    _, body, _, (index, _) = locate(module, old)
    _check_order(body[index + 1 :], new)
    updated = update(module, [old], new)
    assert updated is not None  # both are one statement (same_thing)
    if updated.decision.lost or updated.decision.regions:
        raise ConflictError("it has comments that joinwright didn't write")
    return updated.text


def same_code(old: InsertInto, new: InsertInto) -> bool:
    """Whether both have the same code, whatever their comments."""
    try:
        one, other = ([unit for _, unit in units(parse_code(op.code, "code"))] for op in (old, new))
    except PlanError:  # recorded code that was changed by hand
        return False
    return one == other


def update(module: cst.Module, known: Sequence[InsertInto], new: InsertInto) -> Updated | None:
    """The code of ``module`` with ``new`` in the place of the old version of it (ADR-0037).

    Args:
        module: The file.
        known: What runs recorded for it: this one first. May be empty for a definition.
        new: One definition, which is found by its name, or one statement, found by its old code.

    Returns:
        ``None`` for several statements, for a block such as an ``if``, and for a statement that
        has the same code and is there twice, or that shares its line with other code.
    """
    snippet = parse_code(new.code, f"InsertInto {new.path!r}: code")
    olds = [parse_code(op.code, f"InsertInto {op.path!r}: code") for op in known]
    now = snippet[0]
    if len(snippet) != 1 or any(len(old) != 1 for old in olds):
        return None
    if is_definition(now):
        path, index = _definition_at(module, new, [old[0] for old in olds])
    elif isinstance(now, cst.SimpleStatementLine) and len(now.body) == 1:
        try:
            path, body, _, (index, _) = locate(module, known[0])
        except ConflictError:  # it shares its line with other code
            return None
        same = [i for i, unit in units(body) if unit == _code(now)]
        if len(same) > 1:
            return None
    else:
        return None
    there = Finder(module, "").body(path)[index]
    if index == 0 and not path:  # libcst keeps what's above the first statement apart
        there = there.with_changes(leading_lines=[*module.header, *there.leading_lines])
        module = module.with_changes(header=[])
    was = olds[0][0] if olds else None
    now_comments, there_comments, *records = (
        _commented(node) for node in (now, there, *(old[0] for old in olds))
    )
    decision = compare(there_comments, records[0] if records else None, now_comments, records[1:])
    above = list(there.leading_lines)
    if decision.above:
        above = [*above[: len(above) - decision.drop], *now.leading_lines]
    line: Stmt
    if isinstance(there, cst.SimpleStatementLine) and isinstance(now, cst.SimpleStatementLine):
        line = there.with_changes(leading_lines=above, body=now.body)
        if decision.beside:
            line = line.with_changes(trailing_whitespace=now.trailing_whitespace)
    else:
        line = now.with_changes(leading_lines=above)
    changed = replace_body(module, path, lambda body: [*body[:index], line, *body[index + 1 :]])
    recorded = now
    if decision.keeps_above:
        recorded = recorded.with_changes(leading_lines=was.leading_lines if was else ())
    if decision.keeps_beside:
        kept = was.trailing_whitespace if isinstance(was, cst.SimpleStatementLine) else None
        recorded = recorded.with_changes(trailing_whitespace=kept or cst.TrailingWhitespace())
    code = textwrap.dedent(new.code)
    left = now
    if decision.same_code:
        without = _left(there, was, unknown(there_comments, [now_comments, *records]))
        if not _commented(without).same_comments(now_comments):
            left = without
    return Updated(
        decision,
        text=changed.code,
        code=code if recorded is now else _text(recorded),
        left=code if left is now else _text(left),
        decorated=bool(getattr(now, "decorators", ())),
        commented=bool(there_comments.above and there_comments.above[-1]),
    )


def _definition_at(
    module: cst.Module, new: InsertInto, olds: Sequence[Stmt]
) -> tuple[tuple[int, ...], int]:
    """The path of the body with the definition of ``new``'s name, and where it is in that.

    If there are several, such as overloads, it's the one that has the new code or an old one.
    """
    finder = Finder(module, f"InsertInto {new.path!r}")
    anchor = new.anchor
    if new.position not in ("start", "end"):
        assert isinstance(anchor, Class | Function | Variable | Statement)
        anchor = anchor.within or Module()
    path = () if isinstance(anchor, Module) else finder.container(anchor)  # type: ignore[arg-type]
    (now,) = parse_code(new.code, "code")
    name = definition(now)
    found = [i for i, node in enumerate(finder.body(path)) if definition(node) == name]
    codes = [_code(node) for node in (now, *olds)]
    body = finder.body(path)
    return path, min(
        found, key=lambda i: codes.index(code) if (code := _code(body[i])) in codes else len(codes)
    )


def _code(statement: Stmt) -> str:
    return units([statement])[0][1]


def _text(statement: Stmt) -> str:
    return cst.Module(body=[statement]).code.strip("\n")


def _commented(statement: Stmt) -> Commented:
    bare = statement.with_changes(leading_lines=())
    beside = ""
    if isinstance(bare, cst.SimpleStatementLine) and (last := bare.trailing_whitespace.comment):
        beside = last.value
    return Commented(
        _code(bare),
        tuple(comments_above(statement)),
        tuple(lines_of(bare)),
        tuple(comments_in(bare)),
        beside,
    )


def _left(there: Stmt, was: Stmt | None, others: Sequence[int]) -> Stmt:
    """``there`` for the manifest, without the comments that are ``others``'.

    What was recorded above it and at the end of its line stays, even if it's gone: the generator's
    isn't new then.
    """
    bare = there.with_changes(leading_lines=())
    if isinstance(bare, cst.SimpleStatementLine):
        end = was.trailing_whitespace if isinstance(was, cst.SimpleStatementLine) else None
        bare = bare.with_changes(trailing_whitespace=end or cst.TrailingWhitespace())
    comments, lines = comments_in(bare), lines_of(bare)
    for row, comment in (comments[index] for index in others):
        lines[row] = lines[row].removesuffix(comment).rstrip()
    gone = {comments[index][0] for index in others}
    text = "\n".join(line for row, line in enumerate(lines) if line or row not in gone)
    (left,) = parse_code(text, "code")
    return left.with_changes(leading_lines=was.leading_lines if was is not None else ())
