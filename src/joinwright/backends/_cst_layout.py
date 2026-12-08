"""Layout helpers for the Python backend: comma-separated items, blank lines, docstrings."""

import re
from collections.abc import Sequence
from typing import Literal

import libcst as cst

type Statement = cst.SimpleStatementLine | cst.BaseCompoundStatement


def append_item[Item: (cst.ImportAlias, cst.BaseElement)](
    items: Sequence[Item],
    new: Item,
    opening: cst.BaseParenthesizableWhitespace | None,
    closing: cst.BaseParenthesizableWhitespace | None,
    *,
    single_tuple: bool = False,
) -> tuple[list[Item], cst.BaseParenthesizableWhitespace | None]:
    """Append ``new`` to comma-separated ``items``, in their layout.

    One line stays one line; one item per line, with or without a trailing comma, stays
    that way. Comments stay with the items they follow.

    Args:
        items: The existing items, at least one.
        new: The item to append, without a comma.
        opening: The whitespace after the opening bracket, if there is one.
        closing: The whitespace before the closing bracket, if there is one. libcst keeps
            the line break after the last item (and its comment) there for lists, and in
            the last comma for imports.
        single_tuple: Whether ``items`` is a one-element tuple, whose trailing comma is
            syntax rather than style.

    Returns:
        The items, and the new whitespace before the closing bracket.
    """
    *rest, last = items
    space = cst.SimpleWhitespace(" ")
    previous = _line_break(rest, opening)
    indent = previous.last_line if previous is not None else cst.SimpleWhitespace("    ")
    comma = last.comma if isinstance(last.comma, cst.Comma) else None
    if comma is not None and isinstance(comma.whitespace_after, cst.ParenthesizedWhitespace):
        # One per line, the break in the trailing comma: the old last item keeps its comma
        # (and comment) but gets the items' indentation; the new one closes.
        after = comma.whitespace_after
        last = last.with_changes(
            comma=comma.with_changes(whitespace_after=after.with_changes(last_line=indent))
        )
        new = new.with_changes(comma=cst.Comma(whitespace_after=_bare(after)))
        return [*rest, last, new], closing
    if isinstance(closing, cst.ParenthesizedWhitespace):
        # One per line, the break before the closing bracket: it moves (with its comment)
        # after the old last item, and a bare one closes after the new item.
        separator = (comma or cst.Comma()).with_changes(
            whitespace_after=closing.with_changes(last_line=indent)
        )
        if comma is not None:
            new = new.with_changes(comma=cst.Comma())
        return [*rest, last.with_changes(comma=separator), new], _bare(closing)
    if comma is not None:  # one line, trailing comma
        last = last.with_changes(comma=cst.Comma(whitespace_after=space))
        if not single_tuple:
            new = new.with_changes(comma=comma)
        return [*rest, last, new], closing
    separator = cst.Comma(whitespace_after=space)
    if previous is not None:
        # One per line: keep the line break and indentation, not a comment after it.
        separator = cst.Comma(whitespace_after=_bare(previous, last_line=previous.last_line))
    return [*rest, last.with_changes(comma=separator), new], closing


def _bare(
    whitespace: cst.ParenthesizedWhitespace, *, last_line: cst.SimpleWhitespace | None = None
) -> cst.ParenthesizedWhitespace:
    """A line break like ``whitespace``, without its comment or blank lines."""
    return cst.ParenthesizedWhitespace(
        first_line=cst.TrailingWhitespace(),
        indent=whitespace.indent,
        last_line=whitespace.last_line if last_line is None else last_line,
    )


def _line_break(
    rest: Sequence[cst.ImportAlias | cst.BaseElement],
    opening: cst.BaseParenthesizableWhitespace | None,
) -> cst.ParenthesizedWhitespace | None:
    """The line break before the last item, if the items are on separate lines."""
    if rest:
        comma = rest[-1].comma
        after = comma.whitespace_after if isinstance(comma, cst.Comma) else None
    else:
        after = opening
    return after if isinstance(after, cst.ParenthesizedWhitespace) else None


def splice(
    body: Sequence[Statement],
    index: int,
    new: Sequence[Statement],
    *,
    blank_lines: int,
    attach: Literal["previous", "following"],
    moved: Sequence[cst.EmptyLine] = (),
) -> list[Statement]:
    """Insert ``new`` into ``body`` at ``index``, with blank lines around it.

    ``new`` sits directly next to the statement it's attached to: the one before it
    (``"previous"``, for code inserted after something), or the one after it
    (``"following"``, for code inserted before something), which then keeps its comments
    but gives its blank lines to ``new``. Definitions (``def``, ``class``) get at least
    ``blank_lines`` blank lines on each side.

    Args:
        body: The statements of a module or block.
        index: Where to insert.
        new: The statements to insert.
        blank_lines: Blank lines around definitions: 2 in a module, 1 in a block.
        attach: Which neighbor ``new`` sits next to.
        moved: Comment lines from the module header that belong to ``body[index]``.
    """
    body = list(body)
    previous = body[index - 1] if index > 0 else None
    following = body[index] if index < len(body) else None
    lines = [*moved, *(following.leading_lines if following is not None else ())]
    run = 0
    while run < len(lines) and lines[run].comment is None:
        run += 1

    def wanted(a: Statement | None, b: Statement | None) -> int:
        return (
            blank_lines
            if a is not None and b is not None and (is_definition(a) or is_definition(b))
            else 0
        )

    if attach == "following" and following is not None:
        before, after = max(run, wanted(previous, new[0])), wanted(new[-1], following)
    else:
        before, after = wanted(previous, new[0]), max(run, wanted(new[-1], following))
    first = new[0].with_changes(
        leading_lines=[*[cst.EmptyLine(indent=False)] * before, *new[0].leading_lines]
    )
    if following is not None:
        body[index] = following.with_changes(
            leading_lines=[*[cst.EmptyLine(indent=False)] * after, *lines[run:]]
        )
    return [*body[:index], first, *new[1:], *body[index:]]


def is_definition(statement: Statement) -> bool:
    """Whether ``statement`` is a ``def`` or ``class`` (decorated or not)."""
    return isinstance(statement, (cst.FunctionDef, cst.ClassDef))


def is_docstring(statement: Statement) -> bool:
    """Whether ``statement`` is a string on its own, as a docstring is."""
    return (
        isinstance(statement, cst.SimpleStatementLine)
        and len(statement.body) == 1
        and isinstance(statement.body[0], cst.Expr)
        and isinstance(statement.body[0].value, (cst.SimpleString, cst.ConcatenatedString))
    )


def is_import(statement: Statement) -> bool:
    """Whether ``statement`` is a line of import statements."""
    return isinstance(statement, cst.SimpleStatementLine) and all(
        isinstance(small, (cst.Import, cst.ImportFrom)) for small in statement.body
    )


def comment_block_start(header: Sequence[cst.EmptyLine]) -> int:
    """Index where the comments directly above the first statement start in ``header``.

    libcst puts all comments before a module's first statement in the module header; the
    comments after the last blank line belong to the statement, except a shebang or
    encoding line.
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
