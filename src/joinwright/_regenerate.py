"""Re-running a generator against the manifest: ADR-0017's rules for generated files.

The engine creates one :class:`Regeneration` per run that uses the manifest. Each
``CreateFile`` or ``Render`` goes through :meth:`Regeneration.create`, which compares the
recorded hash, the file on disk and the new output (rows F1 to F8), writes to the workspace
or collects a hand edit or conflict, and keeps the records up to date. :meth:`check`
stops the run if anything was collected; :meth:`finish` returns the new manifest.
"""

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

from joinwright._manifest import (
    MANIFEST_PATH,
    EditRecord,
    FileRecord,
    Manifest,
    RunKey,
    hash_text,
    loads,
    sorted_runs,
)
from joinwright._plan import Operation, Plan
from joinwright._records import describe_edit, in_its_language, op_of, record_of
from joinwright._workspace import Workspace
from joinwright.backends._base import BackendRegistry, EditBackend
from joinwright.errors import (
    AnchorError,
    ConflictError,
    HandEditError,
    JoinwrightError,
    PlanError,
)
from joinwright.ops._code import InsertInto
from joinwright.ops._config import AddDependency, AppendToArray, SetKey, format_key, package_name
from joinwright.ops._files import CreateFile, CreateOnce, Render
from joinwright.ops._region import ReplaceRegion

__all__ = ["Kept", "OnHandEdit", "Regeneration", "Skipped"]

OnHandEdit = Literal["stop", "keep", "overwrite"]
"""What a run does with files changed by hand: stop, keep them, or overwrite them."""

_REFORMATTED = " (only reformatted: same code and comments)"


@dataclass(frozen=True)
class Kept:
    """Something a run left as it is instead of writing its new version (``--keep``).

    Args:
        path: The file, relative to the project root.
        what: ``"file"`` for a generated file; for an edit, what it inserts.
        reason: Why, e.g. ``"changed by hand"``.
    """

    path: str
    what: str
    reason: str


@dataclass(frozen=True)
class Skipped:
    """Something a run didn't write because it was removed by hand (``--restore`` writes it).

    Args:
        path: The file, relative to the project root.
        what: ``"file"`` for a generated file; for an edit, what it inserts.
        reason: Why, e.g. ``"deleted by hand"`` or ``"removed by hand"``.
    """

    path: str
    what: str
    reason: str


@dataclass(frozen=True)
class _Conflict:
    path: str  # what's listed: the file, or for an edit "path: what"
    message: str
    hint: str
    note: str = ""
    edit: bool = False
    replaceable: bool = True  # by --overwrite


@dataclass(frozen=True)
class _HandEdit:
    label: str
    path: str
    reformatted: bool = False
    edit: bool = False
    reason: str = ""  # why --overwrite can't replace it, if it can't


type _Outcome = Literal["there", "missing", "conflict"]


class Regeneration:
    """The manifest's view of one run.

    Args:
        workspace: The run's workspace; the manifest is read from it.
        run: The run's key, recorded on everything it writes.
        on_hand_edit: What to do with files changed by hand.
        restore: Whether to write files that were deleted by hand again.
        registry: Returns the edit backends, to recognize reformatting.

    Raises:
        ManifestError: if the manifest can't be read.
    """

    def __init__(
        self,
        workspace: Workspace,
        run: RunKey,
        *,
        on_hand_edit: OnHandEdit,
        restore: bool,
        registry: Callable[[], BackendRegistry],
    ) -> None:
        self._workspace = workspace
        self._run = run
        self._on_hand_edit = on_hand_edit
        self._restore = restore
        self._registry_factory = registry
        self._registry_instance: BackendRegistry | None = None
        text = workspace.read(MANIFEST_PATH)
        self.old = loads(text) if text is not None else Manifest()
        self._files = dict(self.old.files)
        self._produced: dict[str, str] = {}  # path -> the content the plan's first op gave it
        self._skipped_paths: set[str] = set()
        self._written: set[str] = set()  # files this run (re)writes, so their edits are new
        self._claims: dict[str, bool] = {}  # path -> whether this run replaces other runs
        self._edits = set(self.old.edits)
        self._touched: set[EditRecord] = set()  # edit records this run made or matched
        self._hand_edits: list[_HandEdit] = []
        self._conflicts: list[_Conflict] = []
        self.kept: list[Kept] = []
        self.skipped: list[Skipped] = []
        self.warnings: list[str] = []
        self.adopted = 0

    def create(self, op_name: str, path: str, content: str) -> None:
        """Apply ``CreateFile``/``Render`` of ``content`` (formatted, ``\\n`` endings)."""
        workspace = self._workspace
        real = workspace.real_path(path)
        if real == MANIFEST_PATH:
            raise PlanError(f"{op_name} {path!r}: joinwright writes {MANIFEST_PATH} itself")
        existing = workspace.read(real)
        if real in self._produced:  # a second op in the plan for the same file
            if self._produced[real] != content:
                raise ConflictError(
                    f"{op_name} {path!r}: the plan already creates the file with different content"
                )
            return
        self._produced[real] = content
        record = self._files.get(real)
        if record is None:
            self._new(op_name, path, real, existing, content)
        elif existing is None:
            self._deleted(real, record, content)
        elif existing == content:  # F4, F6: the file is what the run would write
            self._claim(real)
        elif hash_text(existing) == record.hash:
            self._update(op_name, path, real, record, content)
        else:
            self._changed(real, record, existing, content)

    def create_once(self, path: str, *, exists: bool) -> bool:
        """Return whether to create the file of a ``CreateOnce``, which isn't recorded.

        If this run recorded the file before, when its generator didn't use ``CreateOnce``,
        that ends, without a warning. A file deleted by hand stays deleted while any run,
        also another generator's, has it recorded (F8).
        """
        real = self._workspace.real_path(path)
        record = self._files.get(real)
        if not exists and record is not None and not self._restore:
            self._produced[real] = ""  # still this run's file
            self._deleted(real, record, "")
            return False
        if record is not None:
            others = tuple(run for run in record.runs if run != self._run)
            if others:
                self._files[real] = replace(record, runs=others, removed=record.removed and exists)
            else:
                del self._files[real]
        if not exists:
            self._written.add(real)  # so the plan's edits to it are new
        return not exists

    def _new(self, op_name: str, path: str, real: str, existing: str | None, new: str) -> None:
        if existing is None:  # F1
            self._write(real, new)
        elif existing == new:  # F2: adopt it
            self._claim(real)
            self.adopted += 1
        elif self._on_hand_edit == "overwrite":  # F3
            self._write(real, new, replace_runs=True)
        else:
            alias = f" ({path!r} is a link to {real!r})" if real != path else ""
            self._conflicts.append(
                _Conflict(
                    real,
                    f"{op_name} {path!r}: the file already exists with different"
                    f" content{alias}, and joinwright won't overwrite it.",
                    f"Move or delete {path} and run again, or run with --overwrite to replace it.",
                )
            )

    def _deleted(self, real: str, record: FileRecord, new: str) -> None:
        if self._restore:  # F8 with --restore
            self._write(real, new)
            return
        self.skipped.append(Skipped(real, "file", "deleted by hand"))
        self._skipped_paths.add(real)
        if not record.removed:  # warn once; a real run records the mark
            self.warnings.append(
                f"skipped {real}, deleted by hand. Run with --restore to create it again."
            )
        self._files[real] = replace(record, removed=True, stale=False)

    def _update(self, op_name: str, path: str, real: str, record: FileRecord, new: str) -> None:
        others = [run for run in record.runs if run != self._run]
        foreign = [run for run in others if run.generator != self._run.generator]
        if not foreign or self._on_hand_edit == "overwrite":  # F5: regenerate it
            # The other runs wrote the old content, so only this run wrote the new one.
            self._write(real, new, replace_runs=True)
            if others and not foreign:
                runs = " and ".join(run.describe() for run in others)
                self.warnings.append(f"updated {real}, last written by {runs}.")
        else:
            owner = foreign[0].describe()
            self._conflicts.append(
                _Conflict(
                    real,
                    f"{op_name} {path!r}: the file was generated by {owner}, and this run's"
                    " output differs.",
                    "Run with --overwrite to replace it with this run's output.",
                    note=f" (generated by {owner})",
                )
            )

    def _changed(self, real: str, record: FileRecord, existing: str, new: str) -> None:
        if self._on_hand_edit == "overwrite":  # F7
            self._write(real, new, replace_runs=True)
        elif self._on_hand_edit == "keep":
            self.kept.append(Kept(real, "file", "changed by hand"))
            self.warnings.append(
                f"kept your changes to {real} instead of writing joinwright's new version."
            )
            self._files[real] = replace(record, removed=False, stale=False)
        else:
            self._hand_edits.append(_HandEdit(real, real, self._equivalent(real, existing, new)))

    def _equivalent(self, path: str, a: str, b: str) -> bool:
        for backend in self._registry().backends_for(path):  # first that can tell
            equivalent = getattr(backend, "equivalent", None)
            if callable(equivalent):
                return bool(equivalent(a, b))
        return False

    def _write(self, real: str, text: str, *, replace_runs: bool = False) -> None:
        self._workspace.write(real, text)
        self._written.add(real)
        self._claim(real, replace_runs=replace_runs)

    def _claim(self, real: str, *, replace_runs: bool = False) -> None:
        self._claims[real] = replace_runs

    def check_plan(self, plan: Plan) -> None:
        """Check every edit in ``plan`` can be recorded, before any op runs.

        Raises:
            PlanError: naming the op and the field that can't be recorded.
        """
        for op in plan.ops:
            if not isinstance(op, CreateFile | CreateOnce | Render):
                record_of(op, self._run)

    def edit(self, op: Operation, backend: EditBackend) -> Operation | None:
        """Decide what to do with the edit ``op`` (rows E1 to E6).

        Returns the op to apply, possibly replacing a definition in place, or ``None`` to
        apply nothing. Hand edits and conflicts are collected for :meth:`check`.
        """
        workspace = self._workspace
        real = workspace.real_path(op.path)
        new = replace(record_of(op, self._run), path=real)
        match = self._match(new, op, backend)
        if real in self._skipped_paths:  # the file was deleted by hand: skip its edits too
            if match is not None:
                self._touched.add(match)
            return None
        source = workspace.read(real)
        if real in self._written or source is None:  # a file this run writes, or no file
            self._record(new, match)
            return op
        if match is None:
            outcome = _outcome(backend, source, op)
            if outcome == "conflict" and self._on_hand_edit != "overwrite":  # E3
                self._conflict(op, real, new, backend, source)
                return None
            self._record(new, None)  # E1, E2
            if outcome == "there":
                self.adopted += 1
                return None
            return _replacing(op)
        old_op = op if _same(match, new) else op_of(match)
        assert old_op is not None  # recorded by the same kind of op
        # Before the recorded op, so that if a dependency doesn't suit the project, the warning
        # is about this requirement and not the recorded one (NotApplicableError).
        now = _outcome(backend, source, op) if isinstance(op, AddDependency) else None
        old = _outcome(backend, source, old_op, missing_anchor=True)
        if match.op != new.op and now == "there":
            old = "there"  # AddDependency finds what an AppendToArray's changed value became
        elif old == "conflict" and isinstance(old_op, AddDependency):
            old = "missing"  # its list is gone, or can't be added to any more
        if old == "missing":  # E6
            return self._removed(op, real, match, new)
        outcome = old if old_op is op else _outcome(backend, source, op)
        if old == "there" or outcome == "there" or self._on_hand_edit == "overwrite":
            self._record(new, match)  # E4, E5 when the hand edit is the new code
            return None if outcome == "there" else _replacing(op)
        label = self._label(real, new, op, backend)
        if self._on_hand_edit == "keep":  # E5
            self.kept.append(Kept(real, label.partition(": ")[2], "changed by hand"))
            self.warnings.append(
                f"kept your changes to {label} instead of joinwright's new version."
            )
            self._record(replace(match, removed=False, stale=False), match)
        else:
            reason = _why_not(backend, source, _replacing(op))
            self._hand_edits.append(_HandEdit(label, real, edit=True, reason=reason))
        return None

    def leave_out(self, op: Operation, backend: EditBackend) -> None:
        """Leave ``op`` out of this run: it doesn't suit the project (NotApplicableError).

        It isn't recorded, so it's tried again on every run. An earlier record of it stays,
        since the generator still wants the edit.
        """
        new = replace(record_of(op, self._run), path=self._workspace.real_path(op.path))
        if new not in self.old.edits:
            self._edits.discard(new)
        match = self._match(new, op, backend)
        if match is not None:
            self._touched.add(match)

    def _match(self, new: EditRecord, op: Operation, backend: EditBackend) -> EditRecord | None:
        """The record of the edit ``new`` stands for: same code, or same definition."""
        place = (new.path, new.run, new.op, new.key, new.anchor, new.position, new.fields)
        candidates = [
            r
            for r in self._edits
            if (r.path, r.run, r.op, r.key, r.anchor, r.position, r.fields) == place
        ]
        for record in candidates:
            if _same(record, new):
                return record
        identity = getattr(backend, "identity", None)
        equivalent = getattr(backend, "equivalent", None)
        name = identity(op) if callable(identity) else None
        for record in candidates:
            if name is not None:
                old_op = op_of(record)
                if old_op is not None and identity(old_op) == name:  # type: ignore[misc]
                    return record
            elif callable(equivalent) and equivalent(record.code or "", new.code or ""):
                return record  # the same code, laid out differently
        return self._match_dependency(new, op) if isinstance(op, AddDependency) else None

    def _match_dependency(self, new: EditRecord, op: AddDependency) -> EditRecord | None:
        """The record of an ``AppendToArray`` that ``op`` takes over from: same list, same
        package. It's for a generator that used one before it used ``AddDependency``."""
        for record in sorted(self._edits - self._touched, key=EditRecord.sort_key):
            if (record.path, record.run, record.key) != (new.path, new.run, new.key):
                continue
            old = op_of(record)
            if isinstance(old, AppendToArray) and package_name(old.value) == package_name(
                op.requirement
            ):
                return record
        return None

    def _record(self, new: EditRecord, old: EditRecord | None) -> None:
        if old is not None:
            self._edits.discard(old)
        self._edits.add(new)
        self._touched.add(new)

    def _removed(
        self, op: Operation, real: str, match: EditRecord, new: EditRecord
    ) -> Operation | None:
        if self._restore:
            self._record(new, match)
            return op
        what = self._what(match)
        self.skipped.append(Skipped(real, what, "removed by hand"))
        if not match.removed:
            self.warnings.append(
                f"skipped an edit removed by hand from {real}: {what}. Run with --restore to"
                " put it back."
            )
        self._record(replace(match, removed=True, stale=False), match)
        return None

    def _conflict(
        self, op: Operation, real: str, new: EditRecord, backend: EditBackend, source: str
    ) -> None:
        try:
            backend.apply(source, op)
        except ConflictError as exc:
            hint = exc.hint or f"Change {real} and run again."
            replaceable = _outcome(backend, source, _replacing(op)) != "conflict"
            if replaceable:
                hint = hint.removesuffix(".") + ", or run with --overwrite to replace it."
            self._conflicts.append(
                _Conflict(
                    self._label(real, new, op, backend),
                    str(exc),
                    hint,
                    note="" if replaceable else f"\n    {exc}",
                    edit=True,
                    replaceable=replaceable,
                )
            )

    def _label(self, real: str, new: EditRecord, op: Operation, backend: EditBackend) -> str:
        """The edit in the list of hand edits and conflicts, and in ``--keep``'s warning.

        It names what's in the file, which may be the user's: a definition by its name, a
        config value by its key, since neither the recorded value nor the new one is theirs.
        """
        if isinstance(op, SetKey):
            return f"{real}: {format_key(op.keys)}"
        identity = getattr(backend, "identity", None)
        name = identity(op) if callable(identity) else None
        if name is None or not isinstance(op, InsertInto):
            shown = None if new.key is not None else in_its_language(op, backend)
            return f"{real}: {shown or describe_edit(new)}"
        place = op.anchor.describe()
        where = f"at the {op.position} of {place}" if op.position in ("start", "end") else place
        if op.position in ("before", "after"):
            where = f"{op.position} {place}"
        return f"{real}: {name} (InsertInto {where})"

    def _registry(self) -> BackendRegistry:
        if self._registry_instance is None:
            self._registry_instance = self._registry_factory()
        return self._registry_instance

    def _what(self, record: EditRecord) -> str:
        """The edit in messages: its identity (``function 'health'``) or its code.

        A config edit is named by its key and value (``tool.ruff.line-length = 88``), which
        say more than its identity, the key alone.
        """
        op = op_of(record)
        if op is not None and record.key is None:
            try:
                name = in_its_language(op, self._registry().backend_for(op))
            except JoinwrightError:
                name = None
            if name is not None:
                return name
        return describe_edit(record)

    def _still_there(self, record: EditRecord) -> bool:
        """Whether the recorded edit is in the file as recorded, after this run's edits."""
        op = op_of(record)
        source = self._workspace.read(record.path)
        if op is None or source is None:
            return False
        if isinstance(op, AddDependency):  # the requirement itself, not one for its package
            op = AppendToArray(op.path, op.key, op.requirement)
        try:
            return self._registry().backend_for(op).apply(source, op) == source
        except JoinwrightError:
            return False

    def check(self) -> None:
        """Stop the run if it found hand edits or conflicts, listing them all.

        Raises:
            HandEditError: if a file was changed by hand (with any conflicts).
            ConflictError: if there are only conflicts.
        """
        hand, conflicts = self._hand_edits, self._conflicts
        if not hand and not conflicts:
            return
        if not hand and len(conflicts) == 1:
            raise ConflictError(conflicts[0].message, hint=conflicts[0].hint)
        lines = []
        if hand:
            one = len(hand) == 1
            edits = [item.edit for item in hand]
            made = "made" if all(edits) else "wrote"
            lines.append(
                f"{_count(len(hand), edits)} {'was' if one else 'were'} changed by hand since"
                f" joinwright {made} {'it' if one else 'them'}, and the new output differs:"
            )
            for item in hand:
                lines.append(f"  {item.label}{_REFORMATTED if item.reformatted else ''}")
                if item.reason:
                    lines.append(f"    {item.reason}")
        if conflicts:
            one = len(conflicts) == 1
            if any(conflict.edit for conflict in conflicts):
                lines.append(
                    f"{len(conflicts)} {'conflict' if one else 'conflicts'} with code this"
                    " generator didn't write:"
                )
            else:
                lines.append(
                    f"{_files(len(conflicts))} already {'exists' if one else 'exist'} with"
                    " different content that this generator didn't write:"
                )
            lines += [f"  {conflict.path}{conflict.note}" for conflict in conflicts]
        lines.append("Nothing was written.")
        message = "\n".join(lines)
        by_hand = (
            "Fix the conflicts that have a reason below them by hand and run again;"
            " --overwrite can't replace those."
        )
        fixable = all(conflict.replaceable for conflict in conflicts)
        if not hand:
            raise ConflictError(
                message,
                hint="Move or delete them and run again, or run with --overwrite to replace them."
                if fixable
                else by_hand,
            )
        it = "it" if len(hand) == 1 else "them"
        if not fixable:
            hint = by_hand
        elif any(item.reason for item in hand):
            hint = (
                "--overwrite can't replace the ones with a reason below them: change those by"
                " hand and run again, or run with --keep to leave hand edits as they are."
            )
        elif all(item.reformatted for item in hand) and not conflicts:
            hint = (
                "Configure [tool.joinwright.format] so joinwright formats its output the"
                " same way, then run again; or run with --overwrite or --keep."
            )
        elif conflicts:  # --keep doesn't resolve conflicts, so don't offer it alone
            hint = (
                "Run with --dry-run --overwrite to see what would replace them; then"
                " --overwrite to replace them. (--keep would leave the hand edits, but not"
                " the other files.)"
            )
        else:
            as_it_is = "as it is" if it == "it" else "as they are"
            hint = (
                f"Run with --dry-run --overwrite to see what would replace {it}; then"
                f" --overwrite to replace {it}, or --keep to leave {it} {as_it_is}."
            )
        raise HandEditError(
            message,
            paths=tuple(dict.fromkeys(item.path for item in hand)),
            conflicts=tuple(conflict.path for conflict in conflicts),
            hint=hint,
        )

    def finish(self) -> Manifest:
        """Return the manifest after the run: new hashes, runs and marks.

        Call after every operation and formatting, so hashes are of the final text.
        """
        files = self._files
        for real, replace_runs in self._claims.items():
            text = self._workspace.read(real)
            assert text is not None  # claimed files exist
            old = files.get(real)
            runs = {self._run} if replace_runs or old is None else {*old.runs, self._run}
            files[real] = FileRecord(real, hash_text(text), sorted_runs(runs))
        for path, record in list(files.items()):
            if self._run not in record.runs or path in self._produced:
                continue
            others = tuple(run for run in record.runs if run != self._run)
            if others:  # another run still writes it
                files[path] = replace(record, runs=others)
            elif not record.stale:
                self.warnings.append(f"{path} is no longer generated by {self._run.describe()}.")
                files[path] = replace(record, stale=True)
        for edit in sorted(self._edits, key=EditRecord.sort_key):
            if edit.run == self._run and edit not in self._touched and not edit.stale:
                still = (
                    ", but it's still in the file; remove it if the new code replaces it"
                    if self._still_there(edit)
                    else ""
                )
                self.warnings.append(
                    f"{edit.path}: {self._what(edit)} is no longer generated by"
                    f" {self._run.describe()}{still}."
                )
                self._edits.discard(edit)
                self._edits.add(replace(edit, stale=True))
        return Manifest(files, tuple(self._edits))


def _files(count: int) -> str:
    return f"{count} file" if count == 1 else f"{count} files"


def _count(count: int, edits: list[bool]) -> str:
    if all(edits):
        return f"{count} edit" if count == 1 else f"{count} edits"
    if not any(edits):
        return _files(count)
    return f"{count} files and edits"


def _same(record: EditRecord, new: EditRecord) -> bool:
    """Whether ``record`` is ``new``, apart from its marks."""
    return replace(record, removed=False, stale=False) == new


def _outcome(
    backend: EditBackend, source: str, op: Operation, *, missing_anchor: bool = False
) -> _Outcome:
    """Whether ``op`` is already in ``source``, missing, or conflicts with what's there.

    With ``missing_anchor``, an anchor that's gone counts as the edit being missing (the
    user removed the place it was in); otherwise the error is raised, as for any run.
    """
    try:
        text = backend.apply(source, op)
    except ConflictError:
        return "conflict"
    except AnchorError:
        if not missing_anchor:
            raise
        return "missing"
    return "there" if text == source else "missing"


def _why_not(backend: EditBackend, source: str, op: Operation) -> str:
    """Why ``op`` can't be applied to ``source``; ``""`` if it can."""
    try:
        backend.apply(source, op)
    except ConflictError as exc:
        return str(exc)
    return ""


def _replacing(op: Operation) -> Operation:
    """``op``, replacing what it would conflict with, if it can (``InsertInto``, ``SetKey``,
    ``ReplaceRegion``)."""
    if isinstance(op, InsertInto | SetKey | ReplaceRegion):
        return dataclasses.replace(op, replace=True)
    return op
