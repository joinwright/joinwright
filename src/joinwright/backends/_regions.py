"""Keeping edits out of marked regions they aren't aimed at (ADR-0021).

A region's content belongs to one :class:`~joinwright.ops.ReplaceRegion`. To a parser its markers
are only comments, so code put "at the end of the file" can land before the last ``END`` marker,
where the region's next update removes it or takes it for a change made by hand.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

from joinwright._plan import Operation
from joinwright.errors import JoinwrightError
from joinwright.ops._code import InsertInto
from joinwright.ops._imports import AddImport
from joinwright.ops._region import MARKER

__all__ = ["Region", "apply_outside", "moved_out", "regions_in"]

type _Lines = list[str]


@dataclass(frozen=True)
class Region:
    """The lines from a region's ``BEGIN`` marker to its ``END`` marker."""

    id: str
    begin: int
    end: int


def regions_in(lines: _Lines) -> dict[str, Region]:
    """The regions in a file, without any inside another."""
    found: dict[str, Region] = {}
    begin: tuple[str, int] | None = None
    for number, line in enumerate(lines):
        match = MARKER.search(line)
        if match is None or any(char.isalnum() for char in line[: match.start()]):
            continue  # not a marker on a line of its own
        if begin is None and match["end"] == "BEGIN":
            begin = (match["id"], number)
        elif begin is not None and match["end"] == "END" and match["id"] == begin[0]:
            found[begin[0]] = Region(*begin, number)
            begin = None
    return found


def _content(lines: _Lines, region: Region) -> _Lines:
    return lines[region.begin + 1 : region.end]


def _changed(before: str, after: str) -> list[str]:
    """The ids of the regions whose content differs."""
    if "BEGIN joinwright:" not in before:
        return []
    old, new = before.splitlines(), after.splitlines()
    regions = regions_in(new)
    return [
        name
        for name, region in regions_in(old).items()
        if name not in regions or _content(old, region) != _content(new, regions[name])
    ]


# --- code ------------------------------------------------------------------------------


def apply_outside(
    source: str,
    op: Operation,
    *,
    apply: Callable[[str, Operation], str],
    parses: Callable[[str], bool],
    placeholders: Callable[[str, str, Operation], Iterable[str]],
) -> str:
    """Apply ``op``, without changing the content of a region it isn't aimed at.

    If it did change a region, it's applied again with one statement in the region's place, so
    that the code goes above or below it. An edit whose anchor is in the region can't be applied
    that way, and stays as it is.

    Args:
        source: The file's text.
        op: The operation.
        apply: Applies an operation to a text.
        parses: Whether a text parses.
        placeholders: Given a name, the content of a region and the operation, the lines of code
            to try in the region's place. The first that parses is used.
    """
    if source.startswith("\ufeff"):  # it stays first, whatever goes above the region
        text = source.removeprefix("\ufeff")
        return "\ufeff" + apply_outside(
            text, op, apply=apply, parses=parses, placeholders=placeholders
        )
    result = apply(source, op)
    hidden = _changed(source, result)
    if not hidden or _replaces(source, op, apply):
        return result
    if isinstance(op, AddImport) and op.names:  # some may be there already, in the region
        missing = [n for n in op.names if apply(source, replace(op, names=(n,))) != source]
        op = replace(op, names=tuple(missing))
    for attempt in _attempts(op):
        moved = _apply_hiding(source, attempt, hidden, apply, parses, placeholders)
        if moved is not None and _is_in(moved, op, apply):
            return moved
    return result


def _replaces(source: str, op: Operation, apply: Callable[[str, Operation], str]) -> bool:
    """Whether ``op`` replaces a definition that's there, so it belongs where that is."""
    if not isinstance(op, InsertInto) or not op.replace:
        return False
    try:
        apply(source, replace(op, replace=False))
    except JoinwrightError:
        return True
    return False


def _is_in(text: str, op: Operation, apply: Callable[[str, Operation], str]) -> bool:
    try:
        return apply(text, op) == text
    except JoinwrightError:
        return False


def _attempts(op: Operation) -> Iterable[Operation]:
    """``op``, and with a semicolon that sets its code apart from the region's: in TypeScript
    without semicolons, two statements may otherwise be read as one."""
    yield op
    if isinstance(op, InsertInto):
        yield replace(op, code=f"{op.code.rstrip()};")
        yield replace(op, code=f";{op.code.strip()}")


def _apply_hiding(
    source: str,
    op: Operation,
    hidden: list[str],
    apply: Callable[[str, Operation], str],
    parses: Callable[[str], bool],
    placeholders: Callable[[str, str, Operation], Iterable[str]],
) -> str | None:
    """Apply ``op`` with the ``hidden`` regions replaced, or ``None`` if that isn't possible."""
    hidden = list(hidden)
    while True:
        masked, texts = source, dict[str, str]()
        for number, region_id in enumerate(hidden):
            lines = masked.splitlines(keepends=True)
            region = regions_in(lines)[region_id]
            first = lines[region.begin]
            indent = first[: len(first) - len(first.lstrip(" \t"))]
            newline = "\n" if lines[region.end].endswith("\n") else ""
            name = f"_joinwright_region_{number}_"
            content = "".join(_content(lines, region))
            for code in placeholders(name, content, op):
                line = f"{indent}{code}{newline}"
                attempt = "".join([*lines[: region.begin], line, *lines[region.end + 1 :]])
                if parses(attempt):
                    break
            else:
                return None
            texts[name] = "".join(lines[region.begin : region.end + 1]).removesuffix("\n")
            masked = attempt
        try:
            result = apply(masked, op)
        except JoinwrightError:  # its anchor is in a region
            return None
        more = _changed(masked, result)  # it may land in the next one
        if not more:
            return _restored(result, texts)
        hidden += more


def _restored(text: str, texts: dict[str, str]) -> str:
    lines = text.splitlines(keepends=True)
    for name, original in texts.items():
        index = next(i for i, line in enumerate(lines) if name in line)
        lines[index] = original + ("\n" if lines[index].endswith("\n") else "")
    return "".join(lines)


# --- config files ----------------------------------------------------------------------


def moved_out(before: str, after: str) -> str:
    """``after`` with lines that were added at the edge of a region moved out of it.

    For formats in which comments don't matter, so moving a line past a marker changes nothing.
    """
    for region_id in _changed(before, after):
        old, lines = before.splitlines(keepends=True), after.splitlines(keepends=True)
        content, region = (
            _content(old, regions_in(old)[region_id]),
            regions_in(lines).get(region_id),
        )
        if region is None:
            continue
        new, size = _content(lines, region), len(content)
        begin, end = lines[region.begin], lines[region.end]
        if new[len(new) - size :] == content:
            block = [*new[: len(new) - size], begin, *content, end]
        elif new[:size] == content:
            added = new[size:]
            if not end.endswith("\n"):
                end, added[-1] = end + "\n", added[-1].removesuffix("\n")
            block = [begin, *content, end, *added]
        else:
            continue
        after = "".join([*lines[: region.begin], *block, *lines[region.end + 1 :]])
    return after
