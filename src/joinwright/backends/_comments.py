"""Whose the comments of a definition or statement are, and what an update does (ADR-0037).

The rules, for every language. A backend says what the comments are: in the file (``there``), in the
code that the manifest has (``was``), and in the new version (``now``). It then writes what
:func:`compare` decides.
"""

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from joinwright.backends._regions import Region, regions_in

__all__ = ["Commented", "Decision", "Updated", "compare", "ends_with", "key", "unknown"]

# Comments that a tool only reads on the line above the code.
_NEXT_LINE = re.compile(
    r"disable-next|ignore[- ]next|@ts-ignore|@ts-expect-error|prettier-ignore"
    r"|biome-ignore|deno-lint-ignore|noinspection|nosemgrep"
)


@dataclass(frozen=True)
class Commented:
    """A definition or a statement, and its comments.

    Args:
        code: The code without comments and layout, to compare.
        above: The lines right above it, blank ones included. For the one in the file, all of
            them up to the code before it.
        lines: Its own lines.
        inside: The comments in it, each with the number of its line.
        beside: The comment at the end of its last line, if that's outside it.
    """

    code: object
    above: tuple[str, ...]
    lines: tuple[str, ...]
    inside: tuple[tuple[int, str], ...]
    beside: str = ""

    @property
    def comments(self) -> list[str]:
        return [key(text) for _, text in self.inside]

    def same_comments(self, other: "Commented") -> bool:
        return (
            self.comments == other.comments
            and _keys(self.above) == _keys(other.above)
            and key(self.beside) == key(other.beside)
        )


@dataclass(frozen=True)
class Decision:
    """What an update does with the comments.

    Args:
        drop: How many lines right above are the generator's, and go.
        above: Whether the new version's comment above is written.
        beside: Whether the comment at the end of the line becomes the new version's.
        keeps_above: Whether the manifest keeps the old comment above, since the new one isn't in
            the file.
        keeps_beside: The same for the one at the end of the line.
        lost: The comments inside that nobody has a record of, and that the update would drop.
        regions: The regions inside that it would drop, and whether each has code in it.
        same_code: Whether the file has the code of the new version.
        there: Whether it also has its comments.
        changed: Whether the new version has other comments than what's recorded.
        writes: With the same code, whether the new comments may be written.
    """

    drop: int
    above: bool
    beside: bool
    keeps_above: bool
    keeps_beside: bool
    lost: tuple[str, ...]
    regions: tuple[tuple[str, bool], ...]
    same_code: bool
    there: bool
    changed: bool
    writes: bool


@dataclass(frozen=True)
class Updated:
    """A file with a new version of a definition or statement, and what the manifest then has.

    Args:
        decision: What happens to the comments.
        text: The file with the new version.
        code: What the manifest has if ``text`` is written.
        left: What it has if the file stays as it is. Only of use if that has the same code.
        decorated: Whether the definition has decorators.
        commented: Whether there's a comment right above it.
    """

    decision: Decision
    text: str
    code: str
    left: str
    decorated: bool
    commented: bool


def key(comment: str) -> str:
    """``comment`` without spaces, which a formatter may change."""
    return "".join(comment.split())


def _keys(lines: Sequence[str]) -> list[str]:
    return [key(line) for line in lines]


def ends_with(lines: Sequence[str], end: Sequence[str]) -> bool:
    """Whether the last of ``lines`` are ``end``, whatever their spaces."""
    return not end or _keys(lines)[-len(end) :] == _keys(end)


def compare(
    there: Commented, was: Commented | None, now: Commented, others: Sequence[Commented] = ()
) -> Decision:
    """Decide what happens to the comments of ``there`` when it becomes ``now``.

    Args:
        there: What's in the file.
        was: What this run has recorded, if it has.
        now: The new version.
        others: What other runs have recorded for it.
    """
    old_above, old_beside = (was.above, was.beside) if was is not None else ((), "")
    as_recorded_above = ends_with(there.above, old_above)
    has_above = bool(now.above) and ends_with(there.above, now.above)
    if old_above:
        above = as_recorded_above
    else:
        above = bool(now.above) and not has_above and not _reads_next_line(there.above)
    beside = key(there.beside) == key(old_beside)
    has_beside = key(there.beside) == key(now.beside)
    regions = _regions(there, now, [*([was] if was is not None else []), *others])
    in_regions = {row for region, _ in regions for row in range(region.begin, region.end + 1)}
    lost = unknown(there, [now, *([was] if was is not None else []), *others])
    lost = [index for index in lost if there.inside[index][0] not in in_regions]
    in_place = has_above if now.above else not (old_above and as_recorded_above)
    changed = was is None or not was.same_comments(now)
    writes = changed
    if was is not None and was.code == now.code:
        writes = changed and there.comments == was.comments and as_recorded_above and beside
    return Decision(
        drop=len(old_above) if above else 0,
        above=above,
        beside=beside,
        keeps_above=bool(now.above) and not above and not has_above,
        keeps_beside=bool(now.beside) and not beside and not has_beside,
        lost=tuple(there.inside[index][1] for index in lost),
        regions=tuple((region.id, code) for region, code in regions),
        same_code=there.code == now.code,
        there=there.comments == now.comments and in_place and has_beside,
        changed=changed,
        writes=writes and not lost and not regions,
    )


def unknown(there: Commented, known: Sequence[Commented]) -> list[int]:
    """Which comments inside ``there`` aren't in ``known``, each counted as often as it's there."""
    left: Counter[str] = Counter()
    for one in known:
        left |= Counter(one.comments)
    found = []
    for index, comment in enumerate(there.comments):
        if left[comment]:
            left[comment] -= 1
        else:
            found.append(index)
    return found


def _reads_next_line(above: Sequence[str]) -> bool:
    """Whether the last comment above is one that's about the line below it."""
    first = len(above) - 1
    while first > 0 and above[first] and not above[first].lstrip().startswith(("#", "/")):
        first -= 1  # a block comment of several lines
    return bool(above) and _NEXT_LINE.search("\n".join(above[first:])) is not None


def _regions(
    there: Commented, now: Commented, known: Sequence[Commented]
) -> list[tuple[Region, bool]]:
    """The regions in ``there`` that neither the generator's versions have, with what's in them."""

    def contents(one: Commented) -> dict[str, list[str]]:
        lines = list(one.lines)
        return {
            region.id: _keys(lines[region.begin + 1 : region.end])
            for region in regions_in(lines).values()
        }

    found = regions_in(list(there.lines))
    if not found:
        return []
    ours = [contents(one) for one in (now, *known)]
    commented = {
        row + offset
        for row, text in there.inside
        if there.lines[row].lstrip().startswith(text.split("\n")[0])
        for offset in range(text.count("\n") + 1)
    }
    result = []
    for name, content in contents(there).items():
        if any(one.get(name) == content for one in ours):
            continue
        rows = range(found[name].begin + 1, found[name].end)
        code = any(there.lines[row].strip() and row not in commented for row in rows)
        result.append((found[name], code))
    return result
