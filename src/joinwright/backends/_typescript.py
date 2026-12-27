"""The TypeScript edit backend, built on tree-sitter (ADR-0026, ADR-0027).

It needs the ``typescript`` extra: ``pip install 'joinwright[typescript]'``. Without it,
editing a TypeScript file is a :class:`~joinwright.errors.BackendError` saying so, before
anything is changed; nothing else needs it.
"""

from collections.abc import Sequence
from dataclasses import replace as replace_fields

from joinwright._plan import Operation
from joinwright.backends._anchors import supports_anchor
from joinwright.backends._comments import Updated
from joinwright.backends._order import Ordered
from joinwright.backends._regions import apply_outside
from joinwright.backends._typescript_code import append_to_list, identity, insert_into
from joinwright.backends._typescript_imports import (
    add_import,
    describe,
    imports_of,
    placeholders,
    swapped,
)
from joinwright.backends._typescript_order import typescript_in_order
from joinwright.backends._typescript_remove import remove
from joinwright.backends._typescript_replace import replace, same_code, same_thing, update
from joinwright.backends._typescript_syntax import comments, parse, read, shape
from joinwright.backends._typescript_uses import still_uses
from joinwright.errors import BackendError, UnsupportedOperationError
from joinwright.ops._code import AppendToList, InsertInto
from joinwright.ops._imports import AddImport

__all__ = ["TypeScriptBackend"]


class TypeScriptBackend:
    """Applies code edits to TypeScript files.

    Supports :class:`~joinwright.ops.AddImport`, described in
    :mod:`joinwright.backends._typescript_imports`, and :class:`~joinwright.ops.InsertInto`
    and :class:`~joinwright.ops.AppendToList`; what each anchor means in TypeScript is
    described in :mod:`joinwright.backends._typescript_code`.
    """

    name = "typescript"
    extensions = (".ts", ".tsx", ".mts", ".cts")

    def supports(self, op: Operation) -> bool:
        """Return whether this backend implements ``op``, including its anchor."""
        if isinstance(op, (InsertInto, AppendToList)):
            return supports_anchor(op.anchor)
        return isinstance(op, AddImport)

    def validate(self, source: str, path: str) -> None:
        """Check that ``source`` parses as TypeScript.

        Raises:
            ParseError: naming ``path`` and the line and column of the problem.
            BackendError: if the ``typescript`` extra isn't installed.
        """
        parse(source, path)

    def describe(self, op: Operation) -> str | None:
        """An import as TypeScript, e.g. ``import { users } from "./users"``."""
        return describe(op) if isinstance(op, AddImport) else None

    def identity(self, op: Operation) -> str | None:
        """What identifies ``op`` across changes to its code: the one name it declares.

        E.g. ``"function 'load'"`` or ``"variable 'LIMIT'"``, for an ``InsertInto`` of one
        declaration; otherwise ``None``.
        """
        return identity(op) if isinstance(op, InsertInto) else None

    def equivalent(self, a: str, b: str) -> bool:
        """Return whether ``a`` and ``b`` have the same code and comments.

        They may be files, statements or class members. ``False`` if either doesn't parse, or
        the ``typescript`` extra isn't installed. Used to tell reformatting from a hand edit.
        """
        for path in ("a.ts", "a.tsx"):
            for wrapper in ("{}", "class _ {{\n{}\n}}"):
                try:
                    trees = [read(wrapper.format(text), path) for text in (a, b)]
                except BackendError:
                    return False
                if not any(tree.root.has_error for tree in trees):
                    one, other = ((shape(tree, tree.root), comments(tree)) for tree in trees)
                    return one == other
        return False

    def apply(self, source: str, op: Operation) -> str:
        """Return ``source`` with ``op`` applied.

        Raises:
            ParseError: if ``source`` isn't valid TypeScript.
            PlanError: if the code or a name in ``op`` isn't valid in TypeScript.
            AnchorError: if ``op``'s anchor isn't in the file, or is ambiguous.
            ConflictError: if the file already has something else by the same name.
            UnsupportedOperationError: if this backend doesn't support ``op``.
        """
        return apply_outside(
            source,
            op,
            apply=_apply,
            parses=lambda text: read(text, op.path).problem() is None,
            placeholders=placeholders,
        )

    def remove(self, source: str, op: Operation) -> str:
        """Return ``source`` without what ``op`` put there; see :class:`EditBackend`.

        Raises:
            ConflictError: with the reason, if it has to stay.
        """
        bom = "\ufeff" if source.startswith("\ufeff") else ""
        return bom + remove(parse(source, op.path), op)

    def same_thing(self, old: Operation, new: Operation) -> bool:
        """Whether ``new`` is a new version of ``old`` (ADR-0034); see :class:`EditBackend`."""
        return isinstance(old, InsertInto) and isinstance(new, InsertInto) and same_thing(old, new)

    def replace(self, source: str, old: Operation, new: Operation) -> str:
        """Return ``source`` with ``new`` where ``old`` is; see :class:`EditBackend`.

        Raises:
            ConflictError: with the reason, if that isn't possible.
        """
        bom = "\ufeff" if source.startswith("\ufeff") else ""
        tree = parse(source, old.path)
        if isinstance(old, InsertInto) and isinstance(new, InsertInto):
            return bom + replace(tree, old, new)
        result = self.apply(self.remove(source, old), new)
        assert isinstance(old, AddImport) and isinstance(new, AddImport)
        text = swapped(tree, old, new)
        # Not if the new one joined another import, or the old one still has other names.
        same = len(imports_of(parse(result, old.path))) == len(imports_of(tree))
        return bom + text if text is not None and same else result

    def same_code(self, old: Operation, new: Operation) -> bool:
        """Whether only comments and layout differ (ADR-0037)."""
        return isinstance(old, InsertInto) and isinstance(new, InsertInto) and same_code(old, new)

    def update(self, source: str, known: Sequence[Operation], new: Operation) -> Updated | None:
        """``source`` with a new version of a declaration or statement, and what happens to its
        comments (ADR-0037); ``None`` if it's neither. ``known`` is what runs have recorded."""
        olds = [op for op in known if isinstance(op, InsertInto)]
        if not isinstance(new, InsertInto) or (not olds and identity(new) is None):
            return None
        updated = update(parse(source, new.path), olds, new)
        if updated is None:
            return None
        bom = "\ufeff" if source.startswith("\ufeff") else ""
        return replace_fields(updated, text=bom + updated.text)

    def in_order(self, before: str, after: str, ops: Sequence[Operation]) -> Ordered:
        """Move updated definitions to below what they need; see :class:`EditBackend`."""
        text = after.removeprefix("\ufeff")
        inserts = [op for op in ops if isinstance(op, InsertInto)]
        result = typescript_in_order(before.removeprefix("\ufeff"), text, inserts)
        return replace_fields(result, text=after[: len(after) - len(text)] + result.text)

    def still_uses(self, source: str, op: Operation, newer: Operation | None = None) -> str | None:
        """A name from ``op`` that ``source`` uses without it; see :class:`EditBackend`."""
        return still_uses(parse(source, op.path), op)


def _apply(source: str, op: Operation) -> str:
    bom = "\ufeff" if source.startswith("\ufeff") else ""
    tree = parse(source, op.path)
    match op:
        case AddImport():
            splices = add_import(tree, op)
        case InsertInto():
            splices = insert_into(tree, op)
        case AppendToList():
            splices = append_to_list(tree, op)
        case _:
            raise UnsupportedOperationError(
                f"the typescript backend has no handler for {type(op).__name__}"
            )
    return bom + tree.spliced(splices)
