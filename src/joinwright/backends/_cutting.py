"""Taking code out of a text without touching what's around it (ADR-0032).

``joinwright prune`` removes whole lines, or one item of a comma-separated list. Everything else,
comments included, stays as it was, byte for byte. Each backend then checks that the result means
what it should.
"""

import re
from collections.abc import Sequence

from joinwright.backends._comments import key
from joinwright.errors import ConflictError

__all__ = ["cut_item", "cut_lines", "cut_only", "own_comments", "split_lines"]


def split_lines(text: str) -> list[str]:
    """The lines of ``text`` with their line breaks. Only ``\\n`` ends one, as for the parsers."""
    return re.findall(r"[^\n]*\n|[^\n]+", text)


def cut_lines(
    lines: Sequence[str], start: int, end: int, *, first: bool = False, spaced: bool = False
) -> list[str]:
    """``lines`` without ``lines[start:end]``, and without the blank lines that went with them.

    Args:
        lines: The lines of a file.
        start: The first line to remove.
        end: The line after the last one to remove.
        first: Whether the lines are the first of an indented block.
        spaced: Whether joinwright sets them apart with blank lines that what's around them
            doesn't need, such as a function between two plain statements.
    """
    above = start
    while above > 0 and not lines[above - 1].strip():
        above -= 1
    below = end
    while below < len(lines) and not lines[below].strip():
        below += 1
    before, after = start - above, below - end
    if first:
        keep = before  # they're below the line that starts the block
    elif above == 0:
        keep = 0
    elif below == len(lines):
        start, keep = above, after  # those above came with the lines
    elif spaced:  # a blank line on one side only came with them
        keep = min(before, after, 1)
    else:
        keep = max(before, after)
    blank = [*lines[above:start], *lines[end:below]][:keep]
    return [*lines[:above], *blank, *lines[below:]]


def own_comments(lines: Sequence[str], start: int, comments: Sequence[str]) -> int:
    """Where the code at line ``start`` begins, with ``comments``, the lines it was inserted with
    above it, if they're still there. Any other comment above it stays."""
    above = start - len(comments)
    if above >= 0 and list(map(key, lines[above:start])) == list(map(key, comments)):
        return above
    return start


def cut_item(
    text: str,
    items: Sequence[tuple[int, int]],
    index: int,
    *,
    comment: str | None = "#",
) -> str:
    """``text`` without one of several ``items`` separated by commas, in the layout they have.

    Args:
        text: The text of a file.
        items: Where each item starts and ends.
        index: The item to remove. There's at least one other.
        comment: What a comment to the end of the line starts with, or ``None`` if there are
            none.

    Raises:
        ConflictError: if there's a comment next to the item that may be about something else.
    """
    start, end = items[index]
    line = _own_line(text, start, end, comment)
    if line is not None:
        before, after = text[: line[0]], text[line[1] :]
        if index == len(items) - 1 and not text[end:].lstrip(" \t").startswith(","):
            previous = items[index - 1][1]  # it's the last one now, without a comma
            before = before[:previous] + before[previous:].replace(",", "", 1)
        return before + after
    if index:
        previous = items[index - 1][1]
        cut, result = text[previous:start], text[:previous] + text[end:]
    else:
        following = items[1][0]
        cut, result = text[end:following], text[:start] + text[following:]
    if cut.strip(" \t\n\\,"):
        raise ConflictError("there's a comment next to it")
    return result


def cut_only(text: str, span: tuple[int, int], *, comment: str = "#") -> str:
    """``text`` without the only item of a list, which is at ``span``."""
    start, end = span
    line = _own_line(text, start, end, comment)
    if line is not None:
        return text[: line[0]] + text[line[1] :]
    comma = re.compile(r"[ \t]*,").match(text, end)
    return text[:start] + text[comma.end() if comma else end :]


def _own_line(text: str, start: int, end: int, comment: str | None) -> tuple[int, int] | None:
    """The lines of an item, if there's nothing else on them but a comma and a comment."""
    first = text.rfind("\n", 0, start) + 1
    remark = f"(?:{re.escape(comment)}.*)?" if comment else ""
    rest = re.compile(rf"[ \t]*,?[ \t]*{remark}\n").match(text, end)
    return None if text[first:start].strip() or rest is None else (first, rest.end())
