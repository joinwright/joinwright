"""``joinwright status``: what joinwright recorded, compared with the files (ADR-0018).

Reads ``.joinwright/manifest.toml`` and the project's files. No project code runs: edits
are checked with the installed edit backends, and a record never makes joinwright import
the module it names.
"""

import contextlib
import os
from collections import Counter
from dataclasses import dataclass
from typing import Literal

from joinwright._manifest import MANIFEST_PATH, EditRecord, FileRecord, hash_text, loads
from joinwright._records import describe_edit, in_its_language, op_of
from joinwright._workspace import Workspace
from joinwright.backends._base import BackendRegistry, default_registry
from joinwright.errors import (
    AnchorError,
    ConflictError,
    InvalidPathError,
    JoinwrightError,
    NotApplicableError,
    ParseError,
    WorkspaceError,
)
from joinwright.ops._config import AddDependency

__all__ = ["Entry", "status", "summarize"]


@dataclass(frozen=True)
class Entry:
    """One recorded file or edit and its state on disk.

    Args:
        path: The file, relative to the project root.
        generator: The generators that recorded it.
        what: ``"file"``, or what the edit inserts.
        kind: ``"file"`` or ``"edit"``.
        state: ``"ok"``, ``"changed by hand"``, ``"removed by hand"``, ``"deleted"`` (a
            file), ``"doesn't parse"``, ``"unknown kind"`` (an edit from a package that
            isn't installed), ``"can't be checked"`` (e.g. its recorded code is invalid)
            or ``"can't be read"`` (the file isn't UTF-8, is a directory, or is a link
            outside the project).
        stale: Whether its run warned it no longer generates it.
        removed: Whether a run noted that it was removed by hand.
        problem: Why it couldn't be checked, if it couldn't.
    """

    path: str
    generator: str
    what: str
    kind: Literal["file", "edit"]
    state: str
    stale: bool = False
    removed: bool = False
    problem: str | None = None

    @property
    def skipped(self) -> bool:
        """Whether it's gone, and runs leave it out because of that."""
        return self.removed and self.state in ("deleted", "removed by hand")

    @property
    def passes(self) -> bool:
        """Whether ``status --check`` accepts it (ADR-0035)."""
        return self.state == "ok" or self.stale or self.skipped


def _why(exc: JoinwrightError) -> str:
    return f"{str(exc).rstrip('.')}. {exc.hint}" if exc.hint else str(exc)


def status(project: str | os.PathLike[str]) -> tuple[Entry, ...] | None:
    """Return every file and edit in the project's manifest with its state, or ``None``.

    ``None`` means there's no manifest. Files come first, sorted by path, then edits in
    the manifest's order.

    Raises:
        ManifestError: if the manifest can't be read.
    """
    workspace = Workspace(project)
    text = workspace.read(MANIFEST_PATH)
    if text is None:
        return None
    manifest = loads(text)
    entries = [_file(workspace, manifest.files[path]) for path in sorted(manifest.files)]
    if manifest.edits:
        registry = default_registry()
        registry.backends_for("")  # load backends from packages, so their kinds are known
        edits = sorted(manifest.edits, key=EditRecord.sort_key)
        entries += [_edit(workspace, registry, record) for record in edits]
    return tuple(entries)


def _file(workspace: Workspace, record: FileRecord) -> Entry:
    problem = None
    try:
        text = workspace.read(record.path)
    except (WorkspaceError, InvalidPathError) as exc:  # not UTF-8, a directory, a link out
        state, problem = "can't be read", _why(exc)
    else:
        state = _file_state(text, record)
    generators = ", ".join(dict.fromkeys(run.generator for run in record.runs))
    return Entry(
        record.path, generators, "file", "file", state, record.stale, record.removed, problem
    )


def _file_state(text: str | None, record: FileRecord) -> str:
    if text is None:
        state = "deleted"
    else:
        state = "ok" if hash_text(text) == record.hash else "changed by hand"
    return state


def _edit(workspace: Workspace, registry: BackendRegistry, record: EditRecord) -> Entry:
    what = describe_edit(record)

    def entry(state: str, problem: str | None = None) -> Entry:
        marks = (record.stale, record.removed)
        return Entry(record.path, record.run.generator, what, "edit", state, *marks, problem)

    op = op_of(record)
    try:
        source = workspace.read(record.path)
    except (WorkspaceError, InvalidPathError) as exc:
        return entry("can't be read", _why(exc))
    if op is None:
        return entry(
            "unknown kind",
            f"{record.path}: joinwright doesn't know {record.op}. Install the package it came from",
        )
    try:
        backend = registry.backend_for(op)
    except JoinwrightError as exc:
        return entry("unknown kind", _why(exc))
    # Invalid recorded code keeps its text here, and is "can't be checked" below.
    with contextlib.suppress(JoinwrightError):
        if record.key is None:  # a config edit's key and value say more than its key alone
            what = in_its_language(op, backend) or what  # function 'health'
    if source is None:
        return entry("removed by hand")
    try:
        backend.validate(source, record.path)
        text = backend.apply(source, op)
    except ConflictError:
        # A dependency's list can't be added to: the package isn't in it.
        gone = isinstance(op, AddDependency)
        return entry("removed by hand" if gone else "changed by hand")
    except (AnchorError, NotApplicableError):
        return entry("removed by hand")
    except ParseError as exc:
        return entry("doesn't parse", _why(exc))
    except JoinwrightError as exc:  # e.g. recorded code that isn't valid Python, or no extra
        return entry("can't be checked", _why(exc))
    return entry("ok" if text == source else "removed by hand")


def summarize(entries: tuple[Entry, ...]) -> str:
    """One line counting what isn't ``ok``, e.g. ``"1 file changed by hand."``."""
    if not entries:
        return f"Nothing is recorded in {MANIFEST_PATH}."
    counts = Counter((entry.kind, entry.state) for entry in entries if entry.state != "ok")
    if not counts and len(entries) == 1:
        return "The one recorded file or edit is as joinwright left it."
    if not counts:
        return f"All {len(entries)} recorded files and edits are as joinwright left them."
    parts = []
    for (kind, state), count in sorted(counts.items()):
        if count > 1:
            state = state.replace("doesn't", "don't")
        parts.append(f"{count} {kind}{'' if count == 1 else 's'} {state}")
    return "; ".join(parts) + "."
