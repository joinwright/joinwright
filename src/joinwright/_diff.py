"""Unified diffs of a plan's changes."""

import difflib
import itertools
from collections.abc import Iterable

from joinwright._workspace import FileChange

__all__ = ["unified_diff"]

_NO_NEWLINE = "\\ No newline at end of file\n"


def _lines(text: str | None, newline: str) -> list[str]:
    # Split on "\n" only: str.splitlines() would also split on form feeds, a lone "\r",
    # U+2028 and others, which git and patch don't treat as line breaks.
    if not text:
        return []
    lines = [f"{line}{newline}" for line in text.split("\n")]
    if text.endswith("\n"):
        lines.pop()
    else:
        lines[-1] = lines[-1].removesuffix(newline)
    return lines


def unified_diff(changes: Iterable[FileChange], *, context: int = 3) -> str:
    """Render ``changes`` as one unified diff, ordered by path.

    Created files are diffed from ``/dev/null`` and deleted files to ``/dev/null``, as
    ``git diff`` does. Lines are split on ``\\n`` only, and a last line without a trailing
    newline is marked with ``\\ No newline at end of file``. Unchanged files are left out.
    Returns ``""`` if nothing changed.

    Each file's lines end the way the file is written (:attr:`FileChange.newline`), so the
    diff of a ``\\r\\n`` file has ``\\r\\n`` content lines, as ``git diff`` gives, and
    applies with ``git apply`` or ``patch -p1``. Header and ``@@`` lines end with ``\\n``.
    A file with mixed line endings is written with one style, so its diff shows every line
    with that style and may not apply to the original.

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
        before = _lines(change.before, change.newline)
        hunks = difflib.unified_diff(before, _lines(change.after, change.newline), n=context)
        # Skip difflib's own ---/+++ header lines; ours are above.
        for line in itertools.islice(hunks, 2, None):
            out.append(line if line.endswith("\n") else f"{line}\n{_NO_NEWLINE}")
    return "".join(out)
