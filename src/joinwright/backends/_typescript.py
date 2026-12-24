"""The TypeScript edit backend, built on tree-sitter (ADR-0026, ADR-0027).

It needs the ``typescript`` extra: ``pip install 'joinwright[typescript]'``. Without it,
editing a TypeScript file is a :class:`~joinwright.errors.BackendError` saying so, before
anything is changed; nothing else needs it.
"""

from joinwright._plan import Operation
from joinwright.backends._anchors import supports_anchor
from joinwright.backends._regions import apply_outside
from joinwright.backends._typescript_code import append_to_list, identity, insert_into
from joinwright.backends._typescript_imports import add_import, describe, placeholders
from joinwright.backends._typescript_remove import remove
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

    def still_uses(self, source: str, op: Operation) -> str | None:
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
