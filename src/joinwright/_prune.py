"""``joinwright prune``: removing what's no longer generated (ADR-0032).

It works on what runs have marked as no longer generated (``stale``), and removes what's still as
joinwright wrote it. Statements go first, then the imports that they may have used, and
then the files, once the edits in them are gone. Nothing that a live record needs is touched: one
that isn't marked, of any run.

No project code runs, so it works when the generator is gone.
"""

from collections.abc import Callable, Collection
from dataclasses import dataclass, replace

from joinwright._diff import unified_diff
from joinwright._edits import is_in, outcome, what_is
from joinwright._manifest import (
    MANIFEST_PATH,
    EditRecord,
    FileRecord,
    Manifest,
    RunKey,
    dumps,
    hash_text,
    loads,
)
from joinwright._overlap import MARKERS, Overlaps, is_dependency, joined, parts_of
from joinwright._records import op_of
from joinwright._workspace import FileChange, Workspace
from joinwright.backends._base import BackendRegistry, EditBackend, default_registry
from joinwright.errors import (
    ConflictError,
    InvalidPathError,
    JoinwrightError,
    NotApplicableError,
    OptionsError,
    ParseError,
    WorkspaceError,
)
from joinwright.ops._region import ReplaceRegion

__all__ = ["CHANGED", "Left", "Pruned", "prune", "prune_runs"]

CHANGED = "changed by hand"
"""The reason for leaving what someone changed, which they can say to keep."""
_DEPENDENCY = "a dependency; remove it if the project doesn't use it"
_REPLACED = "there before joinwright, and replaced; remove it if you don't need it"


@dataclass(frozen=True)
class Left:
    """Something that's no longer generated, and that ``prune`` left.

    Args:
        what: What it is, e.g. ``"main.py: import json"``.
        reason: Why it was left.
        recorded: Whether it stays recorded, so that the next ``prune`` tries again.
    """

    what: str
    reason: str
    recorded: bool = True


@dataclass(frozen=True)
class Pruned:
    """What :func:`prune` did, or with ``dry_run`` would do.

    Args:
        changes: The files it deleted and modified.
        diff: The changes as a unified diff.
        dry_run: Whether nothing was written.
        left: What it left, with the reasons.
        kept: The files that ``--keep`` named.
        manifest_updated: Whether the manifest changed.
        found: Whether anything was marked as no longer generated.
        recorded: Whether anything is recorded at all.
    """

    changes: tuple[FileChange, ...]
    diff: str
    dry_run: bool
    left: tuple[Left, ...]
    kept: tuple[str, ...]
    manifest_updated: bool
    found: bool
    recorded: bool


def prune(
    workspace: Workspace,
    paths: Collection[str] = (),
    *,
    keep: Collection[str] = (),
    dry_run: bool,
) -> Pruned:
    """Remove what's marked as no longer generated, if it's still as joinwright wrote it.

    Args:
        workspace: The project.
        paths: Only prune these files.
        keep: Leave these files as they are, and drop what's marked in them from the manifest.
        dry_run: If true, write nothing.

    Raises:
        OptionsError: if nothing is marked in one of ``paths`` or ``keep``.
        WriteError: if the files can't be written.
    """
    text = workspace.read(MANIFEST_PATH)
    manifest = Manifest() if text is None else loads(text)
    marked = {path for path, record in manifest.files.items() if record.stale}
    marked |= {edit.path for edit in manifest.edits if edit.stale}
    kept = _marked_paths(workspace, keep, marked)
    only = _marked_paths(workspace, paths, marked)
    pruning = _Pruning(
        workspace,
        files={p: r for p, r in manifest.files.items() if not (r.stale and p in kept)},
        edits={edit for edit in manifest.edits if not (edit.stale and edit.path in kept)},
        selected=lambda record: record.stale and (not only or record.path in only),
    )
    return pruning.perform(manifest, kept=kept, found=bool(marked), dry_run=dry_run)


def _marked_paths(
    workspace: Workspace, paths: Collection[str], marked: Collection[str]
) -> tuple[str, ...]:
    found = []
    for path in paths:
        real = workspace.real_path(path)
        if real not in marked:
            raise OptionsError(f"nothing in {path} is marked as no longer generated")
        found.append(real)
    return tuple(dict.fromkeys(found))


def prune_runs(workspace: Workspace, runs: Collection[RunKey], *, dry_run: bool) -> Pruned:
    """Remove everything that ``runs`` made, and that no other run needs.

    What has to stay is recorded as no longer generated.
    """
    text = workspace.read(MANIFEST_PATH)
    assert text is not None  # the runs are recorded there
    manifest = loads(text)
    files, own = dict(manifest.files), set()
    for path, record in manifest.files.items():
        others = tuple(run for run in record.runs if run not in runs)
        if others:
            files[path] = replace(record, runs=others)
        else:
            files[path] = replace(record, stale=True, removed=False)
            own.add(path)
    edits = {
        replace(edit, stale=True, removed=False) if edit.run in runs else edit
        for edit in manifest.edits
    }

    def selected(record: FileRecord | EditRecord) -> bool:
        return record.path in own if isinstance(record, FileRecord) else record.run in runs

    pruning = _Pruning(workspace, files=files, edits=edits, selected=selected)
    return pruning.perform(manifest, kept=(), found=True, dry_run=dry_run)


class _Pruning:
    """One ``prune``, in memory until it's all done."""

    def __init__(
        self,
        workspace: Workspace,
        *,
        files: dict[str, FileRecord],
        edits: set[EditRecord],
        selected: Callable[[FileRecord | EditRecord], bool],
    ) -> None:
        self._workspace = workspace
        self._files = files
        self._edits = edits
        self._live = sorted(
            (edit for edit in edits if not edit.stale and not edit.removed),
            key=EditRecord.sort_key,
        )
        self._stale_files = [path for path in sorted(files) if selected(files[path])]
        self._left: dict[object, Left] = {}
        self._registry_instance: BackendRegistry | None = None
        self._overlaps = Overlaps(self._registry)
        # The parts of each entry that are still to be removed; none of what a live one covers.
        self._todo = {
            edit: [
                part
                for left in self._overlaps.left_of(edit, self._live)
                for part in (parts_of(left).values() if edit.op == "AddImport" else ()) or (left,)
            ]
            for edit in sorted(edits, key=EditRecord.sort_key)
            if selected(edit)
        }
        self._sizes = {edit: len(parts) for edit, parts in self._todo.items()}

    def _registry(self) -> BackendRegistry:
        if self._registry_instance is None:
            self._registry_instance = default_registry()
        return self._registry_instance

    def perform(
        self, manifest: Manifest, *, kept: tuple[str, ...], found: bool, dry_run: bool
    ) -> Pruned:
        """Remove what can be removed, and write it."""
        self._remove_files()
        self._remove_edits(lambda record: record.op != "AddImport")
        self._remove_edits(lambda record: record.op == "AddImport")
        self._remove_files()
        self._finish_edits()
        new = Manifest(self._files, tuple(self._edits))
        updated = new != manifest
        if updated:
            self._workspace.write(MANIFEST_PATH, dumps(new))
        changes = tuple(c for c in self._workspace.changes() if c.path != MANIFEST_PATH)
        if not dry_run:
            self._workspace.commit()
        return Pruned(
            changes=changes,
            diff=unified_diff(changes),
            dry_run=dry_run,
            left=tuple(sorted(self._left.values(), key=lambda left: left.what)),
            kept=kept,
            manifest_updated=updated,
            found=found,
            recorded=bool(manifest.files or manifest.edits),
        )

    # --- files ---------------------------------------------------------------------------

    def _remove_files(self) -> None:
        for path in list(self._stale_files):
            record = self._files[path]
            if record.adopted and not record.replaced:  # the edits in it are still pruned
                left = None
            else:
                left = self._remove_file(record)
                if left is None:
                    self._drop_edits(path)
            if left is not None:
                self._left[path] = left
                continue
            self._left.pop(path, None)
            self._stale_files.remove(path)
            del self._files[path]

    def _remove_file(self, record: FileRecord) -> Left | None:
        """Delete a file, or say why it's left. ``None`` if it's gone."""
        path = record.path
        try:
            text = self._workspace.read(path)
        except (InvalidPathError, WorkspaceError):
            return Left(path, "it can't be read")
        if text is None:
            return None
        if record.replaced:
            return Left(path, _REPLACED, recorded=False)
        same = hash_text(text) == record.hash
        for edit in sorted(self._edits, key=EditRecord.sort_key):
            # One that's no longer generated is part of a file that's exactly as recorded.
            if (
                edit.path == path
                and (not edit.stale or (not same and edit.run not in record.runs))
                and is_in(self._registry(), edit, text)
            ):
                return Left(path, f"{edit.run.describe()} has edits in it")
        if not same:
            return Left(path, CHANGED)
        self._workspace.delete(path)
        return None

    def _drop_edits(self, path: str) -> None:
        """Drop the entries of edits in a file that's gone, or that's the user's now."""
        for edit in [edit for edit in self._edits if edit.path == path and edit.stale]:
            self._todo.pop(edit, None)
            self._edits.discard(edit)

    # --- edits ---------------------------------------------------------------------------

    def _remove_edits(self, wanted: Callable[[EditRecord], bool]) -> None:
        """Remove edits until there's nothing more to remove: one can be in another."""
        progress = True
        while progress:
            progress = False
            for record in [record for record in self._todo if wanted(record)]:
                if self._stays_with_file(record):
                    continue
                parts = self._todo[record]
                rest = [part for part in parts if not self._remove_edit(record, part)]
                progress |= len(rest) < len(parts)
                self._todo[record] = rest

    def _stays_with_file(self, record: EditRecord) -> bool:
        """Whether a run made the edit in a file of its own, which is left or goes as a whole."""
        file = self._files.get(record.path)
        return file is not None and file.stale and record.run in file.runs

    def _remove_edit(self, record: EditRecord, part: EditRecord) -> bool:
        """Remove one part of an entry. If it has to stay, the reason is in ``_left``."""
        reason = self._try(record, part)
        key = (record, part)
        if reason is None:
            self._left.pop(key, None)
            return True
        self._left[key] = Left(
            f"{part.path}: {what_is(self._registry(), part)}",
            reason,
            recorded=reason not in (_DEPENDENCY, _REPLACED),
        )
        return False

    def _try(self, entry: EditRecord, part: EditRecord) -> str | None:
        """Remove ``part`` of ``entry`` from its file, and return why not if it has to stay."""
        path, op = part.path, op_of(part)
        try:
            source = self._workspace.read(path)
        except (InvalidPathError, WorkspaceError):
            return "it can't be read"
        if source is None:
            return None
        file = self._files.get(path)
        if file is not None and not file.stale and hash_text(source) == file.hash:
            return None  # what's in it is the file's own
        try:
            if op is None:
                raise ConflictError("it's of a kind that isn't installed, so it can't be checked")
            backend = self._registry().backend_for(op)
            backend.validate(source, path)
            state = outcome(backend, source, op, missing_anchor=True)
            if state == "missing" or (state == "conflict" and part.op == "AddDependency"):
                return None
            if is_dependency(part):
                return _DEPENDENCY
            if part.adopted is True:
                return _REPLACED
            if state == "conflict":
                return self._needed_by(source, part, backend) or CHANGED
            text = self._without(source, part, backend)
            self._check_parses(source, text, path)
        except ParseError:
            return f"{path} can't be parsed"
        except NotApplicableError:  # the list of dependencies is gone
            return None
        except ConflictError as exc:
            return str(exc)
        except JoinwrightError:
            return "it can't be checked"
        # What's also to be removed counts, so that something it's a part of goes first: without
        # tool.x.a, tool.x would look like it was changed by hand.
        others = [
            other
            for record, parts in self._todo.items()
            if record != entry
            for other in parts
            if not self._overlaps.covers(part, other)
        ]
        for edit in [*self._live, *others]:
            if (
                edit.path == path
                and is_in(self._registry(), edit, source)
                and not is_in(self._registry(), edit, text)
            ):
                return f"{edit.run.describe()} needs it"
        self._workspace.write(path, text)
        return None

    def _without(self, source: str, part: EditRecord, backend: EditBackend) -> str:
        op = op_of(part)
        if part.adopted == (MARKERS,) and isinstance(op, ReplaceRegion):
            return backend.apply(source, replace(op, content="", replace=True))
        remove = getattr(backend, "remove", None)  # optional: see EditBackend
        if not callable(remove):
            raise ConflictError(f"the {backend.name} edit backend can't remove it")
        return str(remove(source, op))

    def _check_parses(self, before: str, after: str, path: str) -> None:
        """Check that a file that parsed still does, for a region too, which can be in any."""
        for backend in self._registry().backends_for(path):
            try:
                backend.validate(before, path)
            except JoinwrightError:
                continue
            try:
                backend.validate(after, path)
            except ParseError:
                raise ConflictError(f"{path} wouldn't parse without it") from None

    def _needed_by(self, source: str, part: EditRecord, backend: EditBackend) -> str | None:
        """The run whose edits are why ``part`` isn't as recorded, if there is one."""
        op = op_of(part)
        assert op is not None  # it was found in the file
        text = source
        for edit in self._live:
            if edit.path != part.path or not is_in(self._registry(), edit, text):
                continue
            inner = op_of(edit)
            assert inner is not None  # it was found in the file
            try:
                text = self._without(text, edit, self._registry().backend_for(inner))
                if outcome(backend, text, op, missing_anchor=True) == "there":
                    return f"{edit.run.describe()} has edits in it"
            except JoinwrightError:
                continue
        return None

    def _finish_edits(self) -> None:
        """Update the entries: what's left of each stays recorded, if ``prune`` may try again."""
        for record, rest in self._todo.items():
            if self._stays_with_file(record):
                continue
            stays = [part for part in rest if self._left[record, part].recorded]
            if stays and len(stays) == self._sizes[record]:
                continue  # nothing of it was removed
            self._edits.discard(record)
            self._edits.update(replace(part, stale=True) for part in joined(stays))
        for path in list(self._stale_files):
            if not self._left[path].recorded:
                del self._files[path]
                self._drop_edits(path)
