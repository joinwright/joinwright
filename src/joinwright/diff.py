"""Unified diffs of a plan's changes."""

import difflib
import itertools
from collections.abc import Iterable

from joinwright.workspace import FileChange

__all__ = ["unified_diff"]

_NO_NEWLINE = "\\ No newline at end of file\n"


def _lines(text: str | None) -> list[str]:
    # Split on "\n" only: str.splitlines() would also split on form feeds, a lone "\r",
    # U+2028 and others, which git and patch don't treat as line breaks.
    if not text:
        return []
    lines = [f"{line}\n" for line in text.split("\n")]
    if text.endswith("\n"):
        lines.pop()
    else:
        lines[-1] = lines[-1][:-1]
    return lines


def unified_diff(changes: Iterable[FileChange], *, context: int = 3) -> str:
    """Render ``changes`` as one unified diff, ordered by path.

    Created files are diffed from ``/dev/null`` and deleted files to ``/dev/null``, as
    ``git diff`` does. Lines are split on ``\\n`` only, and a last line without a trailing
    newline is marked with ``\\ No newline at end of file``. Unchanged files are left out.
    Returns ``""`` if nothing changed.

    The texts are compared as the workspace holds them, with ``\\n`` line endings. The
    output applies with ``git apply`` or ``patch -p1`` to files that use ``\\n`` on disk,
    but not to files that use ``\\r\\n``.

    Args:
        changes: The file changes to render.
        context: Lines of unchanged context around each change.
    """
    out: list[str] = []
    for change in sorted(changes, key=lambda c: c.path):
        if change.before == change.after:
            continue
        old = "/dev/null" if change.before is None else f"a/{change.path}"
        new = "/dev/null" if change.after is None else f"b/{change.path}"
        out.append(f"--- {old}\n+++ {new}\n")
        hunks = difflib.unified_diff(_lines(change.before), _lines(change.after), n=context)
        # Skip difflib's own ---/+++ header lines; ours are above.
        for line in itertools.islice(hunks, 2, None):
            out.append(line if line.endswith("\n") else f"{line}\n{_NO_NEWLINE}")
    return "".join(out)
