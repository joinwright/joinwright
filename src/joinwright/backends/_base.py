"""The edit backend protocol, and the registry that finds the backend for an operation."""

import importlib.metadata
from collections.abc import Iterable, Sequence
from pathlib import PurePosixPath
from typing import Protocol, runtime_checkable

from joinwright._exceptions import describe_exception
from joinwright._plan import Operation
from joinwright.errors import BackendError, UnsupportedOperationError

__all__ = ["ENTRY_POINT_GROUP", "BackendRegistry", "EditBackend", "default_registry"]

ENTRY_POINT_GROUP = "joinwright.backends"

_ANY = "*"  # in a backend's extensions: it handles every file


@runtime_checkable
class EditBackend(Protocol):
    """Applies operations to the text of one kind of file.

    Backends are stateless and work on text only: the engine reads and writes files. The
    text they get and return uses ``\\n`` line endings.

    A backend may also define ``equivalent(a: str, b: str) -> bool``: whether two texts
    have the same code and comments, so they differ only in formatting. If it does, the
    error for a generated file changed by hand says when the change was only reformatting
    (ADR-0017). It's optional, so it isn't part of this protocol.

    It may also define ``identity(op: Operation) -> str | None``: what identifies ``op``
    across changes to its code, e.g. ``"function 'health'"`` for an ``InsertInto`` of one
    definition, so the manifest can update it in place instead of seeing a new edit
    (ADR-0016). For an operation from a package, that also needs ``replace``, see below. It has to
    say everything that tells two things apart, and messages show it. Also optional.

    And it may define ``describe(op: Operation) -> str | None``: ``op`` in the file's
    language, for messages and ``joinwright status``, e.g. ``import { users } from
    "./users"``. Without it, or if it returns ``None``, an edit is shown as it's recorded
    in the manifest (ADR-0026). Also optional.

    And it may define ``remove(source: str, op: Operation) -> str``: ``source`` without what
    ``op`` put there, for ``joinwright prune`` (ADR-0032). It's only called if ``apply`` changes
    nothing, and for an import with one name at a time. It mustn't change anything else, and
    raises a :class:`~joinwright.errors.ConflictError` with the reason, e.g. ``"it shares a line
    with other code"``, if ``op`` has to stay. Without it, ``prune`` leaves the backend's edits.
    Also optional.

    With ``remove``, it may define ``still_uses(source: str, op: Operation, newer: Operation |
    None = None) -> str | None``: a name that ``op`` defined or imported, and that ``source``, the
    file without it, still uses. ``prune`` then puts the edit back. ``newer`` is a new version of
    ``op`` that's in the file as well (ADR-0034), so what uses that one doesn't count.
    Also optional.

    For a generator that changes a statement (ADR-0034), it may define both
    ``same_thing(old: Operation, new: Operation) -> bool``, whether ``new`` is a new version of
    ``old`` and not one more statement, and ``replace(source: str, old: Operation, new: Operation)
    -> str``: ``source`` with ``new`` in the place of ``old``, which is there as it was made. It
    raises a :class:`~joinwright.errors.ConflictError` if that isn't possible, also if ``new`` uses
    a name that's only defined below it. An import is
    replaced one name at a time, without asking ``same_thing``, and needs ``remove`` too. Without
    them, the new statement goes next to the old one. Also optional.

    For operations from packages (ADR-0038), what's updated in place depends on the methods:

    - With ``identity`` and ``replace``, an operation is updated as a ``SetKey`` is, and
      ``same_thing`` isn't asked. Then ``replace`` is also called with ``--overwrite`` if ``old``
      isn't there as it was made: it replaces whatever has the identity. ``old`` is ``new`` itself
      if nobody recorded what's there. If the file has several, and ``old`` is one, it's that one.
    - With ``same_thing`` and ``replace``, or if ``identity`` returns ``None``, it's replaced as a
      statement is.
    - Otherwise a changed operation is applied like any new one.

    ``replace`` raises a :class:`~joinwright.errors.ConflictError` if nothing has the identity.
    ``apply`` has to change nothing afterwards, or the run fails. And ``apply`` should raise a
    :class:`~joinwright.errors.ConflictError` if there's another value: if it adds a second one
    instead, a value changed by hand counts as removed.
    """

    # Read-only, so a plain class attribute like ``extensions = (".py", ".pyi")`` matches.
    @property
    def name(self) -> str:
        """A short name for messages, e.g. ``"python"``."""
        ...  # pragma: no cover - Protocol body, never called

    @property
    def extensions(self) -> tuple[str, ...]:
        """The file extensions this backend handles, with the dot, e.g. ``(".py", ".pyi")``;
        ``("*",)`` for every file."""
        ...  # pragma: no cover - Protocol body, never called

    def supports(self, op: Operation) -> bool:
        """Return whether this backend can apply ``op``."""
        ...  # pragma: no cover - Protocol body, never called

    def apply(self, source: str, op: Operation) -> str:
        """Return ``source`` with ``op`` applied.

        Must be idempotent: applying ``op`` to its own output returns the output unchanged.

        Raises:
            JoinwrightError: or a subclass, naming ``op.path``, if ``op`` can't be applied,
                e.g. because an anchor is missing.
            NotApplicableError: if ``op`` should be left out of this project, with the
                message as a warning, and the rest of the plan applied.
        """
        ...  # pragma: no cover - Protocol body, never called

    def validate(self, source: str, path: str) -> None:
        """Check that ``source``, the text of ``path``, parses.

        Raises:
            ParseError: naming ``path`` and where the problem is, if it doesn't parse.
        """
        ...  # pragma: no cover - Protocol body, never called


class BackendRegistry:
    """Finds the backend for an operation.

    Args:
        backends: The built-in backends, asked first, in order.
        entry_points: Whether to also load backends from the ``joinwright.backends``
            entry point group. They're loaded the first time no built-in backend supports
            an operation.
    """

    def __init__(self, backends: Sequence[EditBackend], *, entry_points: bool = True) -> None:
        self._builtins = tuple(backends)
        self._plugins: tuple[EditBackend, ...] | None = None if entry_points else ()

    def backend_for(self, op: Operation) -> EditBackend:
        """Return the backend that applies ``op`` to its file.

        Raises:
            UnsupportedOperationError: if no backend supports ``op`` for that file type. The
                message lists the backends that were tried.
            BackendError: if a backend from an installed package can't be loaded.
        """
        suffix = PurePosixPath(op.path).suffix
        tried = []
        for backend in self._candidates():
            if suffix in backend.extensions:
                if backend.supports(op):
                    return backend
                tried.append(backend.name)
        for backend in self._candidates():
            if _ANY in backend.extensions and backend.supports(op):
                return backend
        op_name = type(op).__name__
        if tried:
            raise UnsupportedOperationError(
                f"{op_name} {op.path!r}: no edit backend supports {op_name} on {suffix} files"
                f" (tried: {', '.join(tried)})",
                hint=_hint(op, tried),
            )
        handled = sorted(
            {ext for backend in self._candidates() for ext in backend.extensions} - {_ANY}
        )
        kind = f"{suffix} files" if suffix else "files without an extension"
        raise UnsupportedOperationError(
            f"{op_name} {op.path!r}: no edit backend handles {kind}"
            f" (backends handle: {', '.join(handled)})",
            hint=_hint(op, tried),
        )

    def backends_for(self, path: str) -> list[EditBackend]:
        """Return the backends that handle ``path``'s file type, in the order they're asked:
        those for its type, then those for every file.

        Raises:
            BackendError: if a backend from an installed package can't be loaded.
        """
        suffix = PurePosixPath(path).suffix
        candidates = list(self._candidates())
        own = [backend for backend in candidates if suffix in backend.extensions]
        return own + [b for b in candidates if _ANY in b.extensions and b not in own]

    def _candidates(self) -> Iterable[EditBackend]:
        yield from self._builtins
        if self._plugins is None:
            self._plugins = tuple(_load_entry_points())
        yield from self._plugins


_CODE_OPS = ("AddImport", "InsertInto", "AppendToList")
_CONFIG_OPS = ("SetKey", "AppendToArray")
# The operations each built-in backend applies, for hints.
_OPS = {
    "python": _CODE_OPS,
    "typescript": _CODE_OPS,
    "toml": (*_CONFIG_OPS, "AddDependency"),
    "json": _CONFIG_OPS,
    "yaml": _CONFIG_OPS,
}


def _hint(op: Operation, tried: Sequence[str]) -> str | None:
    """Which of joinwright's operations to use, if ``op`` is one meant for other files."""
    op_name = type(op).__name__
    if not any(op_name in names for names in _OPS.values()):
        return None  # a package's own
    if not tried:
        return "To edit part of any other text file, use ReplaceRegion."
    names = next((_OPS[name] for name in tried if name in _OPS), ())
    if not names or op_name in names:  # it's the anchor that isn't supported
        return None
    return f"For {PurePosixPath(op.path).suffix} files, use {', '.join(names[:-1])} or {names[-1]}."


def _load_entry_points() -> list[EditBackend]:
    backends = []
    for entry_point in importlib.metadata.entry_points(group=ENTRY_POINT_GROUP):
        dist = entry_point.dist
        origin = f"{dist.name} {dist.version}" if dist else "an unknown package"
        where = f"entry point {entry_point.name!r} ({entry_point.value}) from {origin}"
        try:
            loaded = entry_point.load()
            backend = loaded() if isinstance(loaded, type) else loaded
        except (Exception, SystemExit) as exc:
            raise BackendError(
                f"can't load the edit backend {where}: {describe_exception(exc)}"
            ) from exc
        if not isinstance(backend, EditBackend) or not _valid_extensions(backend.extensions):
            raise BackendError(
                f"{where} isn't an edit backend: it needs name, extensions (a tuple of"
                " strings like '.py', or '*' for every file), supports(), apply() and"
                " validate()"
            )
        backends.append(backend)
    return backends


def _valid_extensions(extensions: object) -> bool:
    return isinstance(extensions, tuple) and all(
        isinstance(ext, str) and (ext.startswith(".") or ext == _ANY) for ext in extensions
    )


def default_registry() -> BackendRegistry:
    """Return a registry of the built-in backends and those from installed packages.

    libcst and tomlkit are imported here, not when joinwright is, so plans that only create
    files and commands like ``joinwright list`` don't pay for them. ruamel.yaml, from the
    ``yaml`` extra, is imported only when a YAML file is edited, and tree-sitter, from the
    ``typescript`` extra, only when a TypeScript file is.
    """
    from joinwright.backends._config_json import JsonBackend
    from joinwright.backends._config_toml import TomlBackend
    from joinwright.backends._config_yaml import YamlBackend
    from joinwright.backends._python_cst import PythonBackend
    from joinwright.backends._region import RegionBackend
    from joinwright.backends._typescript import TypeScriptBackend

    return BackendRegistry(
        [
            PythonBackend(),
            TypeScriptBackend(),
            TomlBackend(),
            JsonBackend(),
            YamlBackend(),
            RegionBackend(),
        ]
    )
