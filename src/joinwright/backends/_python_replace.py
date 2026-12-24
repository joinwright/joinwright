"""Replacing a Python statement with a new version of it (ADR-0034)."""

import ast
import textwrap
from collections.abc import Sequence

import libcst as cst

from joinwright.backends._python_code import parse_code, replace_body
from joinwright.backends._python_remove import check_comments, comments_above, locate
from joinwright.backends._python_uses import defined
from joinwright.errors import ConflictError
from joinwright.ops._code import InsertInto

__all__ = ["replace", "same_thing"]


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
    path, body, (was,), (index, _) = locate(module, old)
    there = body[index]
    check_comments([there], [was])
    _check_order(body[index + 1 :], new)
    (now,) = parse_code(new.code, f"InsertInto {new.path!r}: code")
    assert isinstance(there, cst.SimpleStatementLine)
    assert isinstance(was, cst.SimpleStatementLine)
    assert isinstance(now, cst.SimpleStatementLine)
    if index == 0 and not path:  # libcst keeps what's above the first statement apart
        there = there.with_changes(leading_lines=[*module.header, *there.leading_lines])
        module = module.with_changes(header=[])
    above, own = list(there.leading_lines), len(was.leading_lines)
    if comments_above(there)[len(above) - own :] == comments_above(was):
        above[len(above) - own :] = now.leading_lines
    comment, own_comment = (line.trailing_whitespace.comment for line in (there, was))
    if comment is None or (own_comment is not None and comment.value == own_comment.value):
        there = there.with_changes(trailing_whitespace=now.trailing_whitespace)
    line = there.with_changes(leading_lines=above, body=now.body)
    return replace_body(module, path, lambda body: [*body[:index], line, *body[index + 1 :]]).code
