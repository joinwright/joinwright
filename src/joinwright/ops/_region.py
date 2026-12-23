"""Marked regions: a span of any text file that joinwright owns (ADR-0021).

A region sits between two marker comments that name it::

    # BEGIN joinwright:routes
    app.include_router(users.router)
    # END joinwright:routes

The markers are found in any comment style: a line is a marker if it contains
``BEGIN joinwright:<id>`` or ``END joinwright:<id>`` anywhere, even inside a string, such
as ``s = "BEGIN joinwright:r"``; comments aren't parsed. New markers are written in the
comment syntax of the file's type, from its extension (or name, for ``Dockerfile`` and
``Makefile``), or the one :class:`ReplaceRegion` is given.
"""

import re
from dataclasses import dataclass, field
from typing import Literal

from joinwright._paths import validate_path
from joinwright._plan import Operation
from joinwright.errors import PlanError

__all__ = ["Comment", "ReplaceRegion", "marker"]

type Comment = str | tuple[str, str]
"""Comment syntax: a line comment's prefix (``"#"``), or a block comment's start and end
(``("<!--", "-->")``)."""

_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:/-]*")
MARKER = re.compile(rf"(?<!\w)(?P<end>BEGIN|END) joinwright:(?P<id>{_ID.pattern})(?![\w.:/-])")
"""A marker in a line: ``BEGIN joinwright:<id>`` or ``END joinwright:<id>``."""


def marker(comment: Comment, end: bool, region_id: str) -> str:
    """The marker line, without indentation or newline: ``# BEGIN joinwright:routes``."""
    text = f"{'END' if end else 'BEGIN'} joinwright:{region_id}"
    if isinstance(comment, str):
        return f"{comment} {text}"
    return f"{comment[0]} {text} {comment[1]}"


@dataclass(frozen=True)
class ReplaceRegion(Operation):
    """Set the content of a marked region in any text file.

    ::

        ops.ReplaceRegion("app/main.py", "routes", "app.include_router(users.router)\\n")
        ops.ReplaceRegion("Dockerfile", "deps", "RUN uv sync --locked\\n")
        ops.ReplaceRegion("LICENSE-HEADER.txt", "license", text, position="start")

    If the file has no region with this id, it's added, with its markers, at the
    ``position``: the ``"end"`` of the file, or its ``"start"`` (after a ``#!`` line). An
    empty region, e.g. markers a user put where the content should go, is filled. A
    region with other content is a :class:`~joinwright.errors.ConflictError`, unless
    ``replace`` is true; with the manifest, a re-run replaces content it wrote, and stops
    on content changed by hand (ADR-0017).

    The content is indented as the ``BEGIN`` marker is. If the file parses as its type
    (Python, TOML, YAML), the edit backend for that type checks it still does; a file
    that doesn't, such as a Helm or cookiecutter template, isn't checked.

    Args:
        path: The file, relative to the project root.
        region_id: The region's name: letters, digits, ``_``, ``.``, ``:``, ``/`` and
            ``-``, not starting with punctuation.
        content: The lines between the markers. A final newline is added if missing.
        position: Where a new region goes: ``"end"`` or ``"start"`` of the file.
        comment: The comment syntax for new markers, for a file whose type joinwright
            doesn't know: ``"#"``, or ``("<!--", "-->")``. ``None`` uses the file type's.
        replace: If the region has other content, replace it. The engine uses this to
            update content it wrote.
    """

    path: str
    region_id: str
    content: str
    position: Literal["start", "end"] = field(default="end", kw_only=True)
    comment: Comment | None = field(default=None, kw_only=True)
    replace: bool = field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", validate_path(self.path))
        where = f"ReplaceRegion {self.path!r}"
        if not isinstance(self.region_id, str) or not _ID.fullmatch(self.region_id):
            raise PlanError(
                f"{where}: region_id must be letters, digits, '_', '.', ':', '/' and '-',"
                f" not starting with punctuation, not {self.region_id!r}"
            )
        if not isinstance(self.content, str):
            raise PlanError(f"{where}: content must be a str, not {self.content!r}")
        content = self.content.replace("\r\n", "\n")
        if content and not content.endswith("\n"):
            content += "\n"
        if any(MARKER.search(line) for line in content.splitlines()):
            raise PlanError(
                f"{where}: the content of region {self.region_id!r} contains a region"
                " marker ('BEGIN joinwright:' or 'END joinwright:'); regions can't nest"
            )
        object.__setattr__(self, "content", content)
        if self.position not in ("start", "end"):
            raise PlanError(f"{where}: position must be 'start' or 'end', not {self.position!r}")
        object.__setattr__(self, "comment", _comment(where, self.comment))


def _comment(where: str, comment: object) -> Comment | None:
    if comment is None:
        return None
    if isinstance(comment, list):
        comment = tuple(comment)
    if isinstance(comment, str) and _plain_comment(comment):
        return comment
    if (
        isinstance(comment, tuple)
        and len(comment) == 2
        and all(isinstance(part, str) and _plain_comment(part) for part in comment)
    ):
        return (comment[0], comment[1])
    raise PlanError(
        f"{where}: comment must be a line comment's prefix like '#', or a block comment's"
        f" start and end like ('<!--', '-->'), not {comment!r}"
    )


def _plain_comment(text: str) -> bool:
    return bool(text) and text == text.strip() and "\n" not in text
