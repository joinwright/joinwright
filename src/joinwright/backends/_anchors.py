"""What backends that look up anchors in code share: which they support, and the errors.

What an anchor means is each backend's to decide (ADR-0015). What to say when one matches
nothing, or several things, isn't about the language.
"""

import difflib
from collections.abc import Mapping, Sequence

from joinwright.anchors import Anchor, Class, Function, Module, Statement, Variable
from joinwright.errors import (
    AmbiguousAnchorError,
    AnchorError,
    AnchorNotFoundError,
    ConflictError,
)
from joinwright.ops._code import InsertInto

__all__ = ["KINDS", "already_defined", "no_single_match", "supports_anchor"]

KINDS = {Class: "class", Function: "function", Variable: "variable"}


def supports_anchor(anchor: Anchor) -> bool:
    """Whether ``anchor``, and the anchors it's ``within``, are joinwright's own."""
    if isinstance(anchor, Module):
        return True
    if isinstance(anchor, (Class, Function, Variable, Statement)):
        return anchor.within is None or supports_anchor(anchor.within)
    return False


def no_single_match(
    op: str,
    anchor: Class | Function | Variable | Statement,
    lines: Sequence[int],
    names: Mapping[str, Sequence[str]],
    code: Sequence[str],
) -> AnchorError:
    """The error for an anchor that doesn't match exactly one statement.

    Args:
        op: The operation, e.g. ``"InsertInto 'app/main.py'"``.
        anchor: What was looked for.
        lines: The line numbers of the statements that match: none, or several.
        names: What the body defines, by kind (``"class"``, ``"function"``, ``"variable"``,
            and any others the language has).
        code: The first line of each statement in the body.
    """
    # describe() names the within anchor; say so when it's the module.
    shown = anchor.describe() + (" in the module" if anchor.within is None else "")
    if lines:
        listed = ", ".join(map(str, lines[:-1])) + f" and {lines[-1]}"
        return AmbiguousAnchorError(
            f"{op}: {len(lines)} statements match {shown} (lines {listed});"
            " joinwright won't guess which one",
            hint="Make the anchor more specific, e.g. with within=.",
        )
    return AnchorNotFoundError(f"{op}: no {shown}{_nearby(anchor, names, code)}")


def _nearby(
    anchor: Class | Function | Variable | Statement,
    names: Mapping[str, Sequence[str]],
    code: Sequence[str],
) -> str:
    """What's there instead of ``anchor``: a close match, or what is there."""
    if isinstance(anchor, Statement):
        close = difflib.get_close_matches(anchor.code.strip(), code, n=1, cutoff=0.6)
        return f"; did you mean {close[0]!r}?" if close else ""
    kind = KINDS[type(anchor)]
    there = names.get(kind, ())
    close = difflib.get_close_matches(anchor.name, there, n=1)
    if close:
        return f"; did you mean {close[0]!r}?"
    for other, found in names.items():
        if other != kind and anchor.name in found:
            article = "an" if other[0] in "aeiou" else "a"
            return f" ({anchor.name!r} is {article} {other} there)"
    plural = "classes" if kind == "class" else f"{kind}s"
    if there:
        return f" ({plural} there: {', '.join(sorted(set(there))[:10])})"
    return f" (there are no {plural} there)"


def already_defined(op: InsertInto, where: str, name: str) -> ConflictError:
    """The error for inserting a definition of ``name`` where there's a different one."""
    return ConflictError(
        f"InsertInto {op.path!r}: {where} already defines {name!r}, differently from the code to"
        " insert, and joinwright won't add a second definition.",
        hint=f"Rename or remove the existing {name!r} in {op.path} and run again.",
    )
