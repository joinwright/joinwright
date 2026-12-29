"""Comparing recorded edits with files, for runs and ``joinwright prune``."""

from collections.abc import Callable, Iterable
from typing import Literal

from joinwright._manifest import EditRecord
from joinwright._plan import Operation
from joinwright._records import describe_edit, in_its_language, op_of
from joinwright.backends._base import BackendRegistry, EditBackend
from joinwright.errors import AnchorError, ConflictError, JoinwrightError
from joinwright.ops._config import AddDependency, AppendToArray
from joinwright.ops._imports import AddImport

__all__ = [
    "Outcome",
    "identity_of",
    "is_in",
    "load_packages",
    "outcome",
    "updates_by_identity",
    "what_is",
]

type Outcome = Literal["there", "missing", "conflict"]


def outcome(
    backend: EditBackend, source: str, op: Operation, *, missing_anchor: bool = False
) -> Outcome:
    """Whether ``op`` is already in ``source``, missing, or conflicts with what's there.

    With ``missing_anchor``, for an edit that was made before, an anchor that's gone counts as
    the edit being missing (the user removed the place it was in), and so does an import whose name
    now means something else. Otherwise, the first raises its error, as for any run.
    """
    try:
        text = backend.apply(source, op)
    except ConflictError:
        return "missing" if missing_anchor and isinstance(op, AddImport) else "conflict"
    except AnchorError:
        if not missing_anchor:
            raise
        return "missing"
    return "there" if text == source else "missing"


def is_in(registry: BackendRegistry, record: EditRecord, source: str | None) -> bool:
    """Whether the recorded edit is in ``source``, the file's text, as recorded."""
    op = op_of(record)
    if op is None or source is None:
        return False
    if isinstance(op, AddDependency):  # the requirement itself, not one for its package
        op = AppendToArray(op.path, op.key, op.requirement)
    try:
        backend = registry.backend_for(op)
        backend.validate(source, record.path)  # apply expects a file that parses
        return backend.apply(source, op) == source
    except JoinwrightError:
        return False


def identity_of(registry: BackendRegistry, record: EditRecord) -> str | None:
    """What identifies the recorded edit across changes to its code or value, if anything."""
    op = op_of(record)
    if op is None:
        return None
    try:
        identity = getattr(registry.backend_for(op), "identity", None)
        return identity(op) if callable(identity) else None
    except JoinwrightError:
        return None


def updates_by_identity(backend: EditBackend) -> bool:
    """Whether ``backend``, a package's, can replace what its operations set (ADR-0038)."""
    return all(callable(getattr(backend, method, None)) for method in ("identity", "replace"))


def load_packages(registry: Callable[[], BackendRegistry], records: Iterable[EditRecord]) -> None:
    """Load the backends from packages if one of ``records`` is of a package's kind.

    A record is only turned back into an operation if its class is imported already.
    """
    if any(":" in record.op or ":" in _kind(record) for record in records):
        registry().backends_for("")


def _kind(record: EditRecord) -> str:
    return str(record.anchor.get("kind")) if record.anchor is not None else ""


def what_is(registry: BackendRegistry, record: EditRecord) -> str:
    """The edit in messages: its identity (``function 'health'``) or its code.

    A config edit is named by its key and value (``tool.ruff.line-length = 88``), which
    say more than its identity, the key alone.
    """
    op = op_of(record)
    if op is not None and record.key is None:
        try:
            name = in_its_language(op, registry.backend_for(op))
        except JoinwrightError:
            name = None
        if name is not None:
            return name
    return describe_edit(record)
