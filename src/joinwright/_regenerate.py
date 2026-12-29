"""Re-running a generator against the manifest: ADR-0017's rules, and ADR-0030's.

The engine creates one :class:`Regeneration` per run that uses the manifest. Each
``CreateFile`` or ``Render`` goes through :meth:`Regeneration.create`, which compares the
recorded hash, the file on disk and the new output (rows F1 to F8), writes to the workspace
or collects a hand edit or conflict, and keeps the records up to date. An edit goes
through :meth:`Regeneration.edit` (rows E1 to E6). A run first takes over the records of the
earlier runs of its setup, so the rules see them as its own. :meth:`check`
stops the run if anything was collected; :meth:`finish` returns the new manifest.
"""

import contextlib
import dataclasses
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from joinwright._batch import Batch
from joinwright._edits import (
    Outcome,
    identity_of,
    is_in,
    load_packages,
    updates_by_identity,
    what_is,
)
from joinwright._edits import outcome as outcome_of
from joinwright._exceptions import describe_exception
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
from joinwright._overlap import (
    MARKERS,
    Overlaps,
    bound_by,
    is_dependency,
    joined,
    parts_of,
    same_package,
    without_names,
)
from joinwright._plan import Operation, Plan
from joinwright._records import (
    describe_edit,
    in_its_language,
    is_from_package,
    op_of,
    record_of,
)
from joinwright._setups import Setup
from joinwright._workspace import Workspace
from joinwright.backends._base import BackendRegistry, EditBackend
from joinwright.backends._comments import Updated
from joinwright.backends._config import FENCE
from joinwright.backends._order import Blocked
from joinwright.backends._region import has_markers
from joinwright.errors import (
    BackendError,
    ConflictError,
    HandEditError,
    JoinwrightError,
    PlanError,
)
from joinwright.ops._code import InsertInto
from joinwright.ops._config import AddDependency, AppendToArray, SetKey, format_key, package_name
from joinwright.ops._files import CreateFile, CreateOnce, Render
from joinwright.ops._imports import AddImport
from joinwright.ops._region import ReplaceRegion

__all__ = [
    "Kept",
    "OnHandEdit",
    "Regeneration",
    "Skipped",
    "Stale",
    "Yielded",
    "stale_warning",
]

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
    ours: str = ""  # the hint, if runs of joinwright's set what's there


@dataclass(frozen=True)
class _HandEdit:
    label: str
    path: str
    reformatted: bool = False
    edit: bool = False
    reason: str = ""  # why --overwrite can't replace it, if it can't
    editors: tuple[RunKey, ...] = ()  # the other runs that edit the generated file
    notes: tuple[str, ...] = ()  # what else the update would drop
    regions: str = ""  # how to have the update and keep the regions it would drop
    lost: tuple[str, ...] = ()  # the comments it would drop, if there's a way to have both
    above: str = ""  # where those can go


@dataclass(frozen=True)
class Yielded:
    """A file or value that a repeated run left to the run that holds it (ADR-0031)."""

    path: str
    content: str = ""  # of a file, as the run would write it
    record: EditRecord | None = None  # of an edit, as the run would record it


@dataclass(frozen=True)
class Stale:
    """Something that a run no longer generates, and that's still in the project.

    Args:
        record: Its entry in the manifest.
        what: How the warning names it, e.g. ``"main.py: import json"``.
    """

    record: FileRecord | EditRecord
    what: str


def stale_warning(stale: Iterable[Stale]) -> list[str]:
    """One warning for everything in ``stale``, if there's anything."""
    items = list(stale)
    if not items:
        return []
    listed, them = stale_list(items)
    return [f"{listed}To remove {them}, run 'joinwright prune' (--dry-run shows what it does)."]


def stale_list(items: Sequence[Stale]) -> tuple[str, str]:
    """What's no longer generated, as text that ends with a newline, and "it" or "them"."""
    names = {
        run.generator: None
        for item in items
        for run in ((item.record.run,) if isinstance(item.record, EditRecord) else item.record.runs)
    }
    lines = dict.fromkeys(item.what for item in items)
    this, it, them = ("this", "it's", "it") if len(lines) == 1 else ("these", "they're", "them")
    text = (
        f"{' and '.join(names)} no longer {'generates' if len(names) == 1 else 'generate'} {this},"
        f" and {it} still in the project:\n"
    )
    return text + "".join(f"  {line}\n" for line in lines), them


class Regeneration:
    """The manifest's view of one run.

    Args:
        workspace: The run's workspace; the manifest is read from it.
        setup: The run, whose key is recorded on everything it writes, and which earlier runs
            it replaces.
        on_hand_edit: What to do with files changed by hand.
        restore: Whether to write files that were deleted by hand again.
        registry: Returns the edit backends, to recognize reformatting.
        batch: What the runs of one ``regenerate`` share, if this is one of them.

    Raises:
        ManifestError: if the manifest can't be read.
    """

    def __init__(
        self,
        workspace: Workspace,
        setup: Setup,
        *,
        on_hand_edit: OnHandEdit,
        restore: bool,
        registry: Callable[[], BackendRegistry],
        batch: Batch | None = None,
    ) -> None:
        self._workspace = workspace
        self._setup = setup
        self._run = setup.run
        self._on_hand_edit = on_hand_edit
        self._restore = restore
        self._registry_factory = registry
        self._registry_instance: BackendRegistry | None = None
        self._batch = batch
        text = workspace.read(MANIFEST_PATH)
        self.old = loads(text) if text is not None else Manifest()
        self._files = dict(self.old.files)
        self._produced: dict[str, str] = {}  # path -> the content the plan's first op gave it
        self._skipped_paths: set[str] = set()
        self._written: set[str] = set()  # files this run (re)writes, so their edits are new
        self._created_once: set[str] = set()
        self._claims: dict[str, bool] = {}  # path -> whether this run replaces other runs
        self._marks: dict[str, tuple[bool, bool]] = {}  # path -> adopted and replaced, if new
        self._overlaps = Overlaps(self._registry)
        self._edits = set(self.old.edits)
        self._touched: set[EditRecord] = set()  # edit records this run made or matched
        self._hand_edits: list[_HandEdit] = []
        self._conflicts: list[_Conflict] = []
        self._plan: list[EditRecord] = []  # the plan's edits, as this run would record them
        self._sources: dict[str, str] = {}  # the files, before the plan's edits
        self.replaced: dict[int, str] = {}  # id(op) -> the file, with it instead of an old one
        self.kept: list[Kept] = []
        self.skipped: list[Skipped] = []
        self.warnings: list[str] = []
        self.adopted = 0
        self.yielded: list[Yielded] = []
        self.stale: list[Stale] = []  # what this run no longer generates, newly
        load_packages(self._registry, self._edits)
        self._recorded = {run for record in self._files.values() for run in record.runs}
        self._recorded |= {edit.run for edit in self._edits}
        self._take_over()
        self._forget_gone()
        self._before = frozenset(self._edits)

    def _take_over(self) -> None:
        """Make the records of earlier runs of this setup this run's (ADR-0030)."""
        replaced = {run for run in self._recorded if self._setup.replaces(run)}
        if not replaced:
            return
        for path, record in self._files.items():
            if not replaced.isdisjoint(record.runs):
                new = {self._run if run in replaced else run for run in record.runs}
                self._files[path] = replace(record, runs=sorted_runs(new))
        places: dict[tuple[object, ...], list[EditRecord]] = {}
        for edit in sorted(self._edits, key=EditRecord.sort_key):
            if edit.run == self._run or edit.run in replaced:
                self._edits.discard(edit)
                own = replace(edit, run=self._run)
                what = self._identity(own) or own.code
                place = (own.path, own.op, own.key, own.anchor, own.position, own.fields, what)
                places.setdefault(place, []).append(own)
        self._edits.update(self._merged(records) for records in places.values())
        left_out = {flag: run for run, flag in self._setup.left_out(sorted_runs(replaced))}
        for flag, run in left_out.items():
            self.warnings.append(
                f"this run leaves out {flag}, which {run.describe()} had, so that option is back"
                " to its default. To change some options and keep the others, use"
                f" 'joinwright regenerate {self._run.generator}'."
            )

    def _merged(self, records: list[EditRecord]) -> EditRecord:
        """One record for several of the same place: the one that matches the file, if any."""
        if len(records) == 1:
            return records[0]
        there = next((record for record in records if self._still_there(record)), None)
        return replace(
            there or records[0],
            removed=there is None and any(record.removed for record in records),
            stale=all(record.stale for record in records),
            adopted=next((record.adopted for record in records if record.adopted), False),
            replaced=any(record.replaced for record in records),
        )

    def _forget_gone(self) -> None:
        """Drop this run's records of what it no longer generates, if that's gone too.

        Whoever removed it did what the warning says, so if the run generates it again, that
        isn't something removed by hand.
        """
        for path, record in list(self._files.items()):
            with contextlib.suppress(JoinwrightError):  # e.g. now a link to outside the project
                if record.stale and self._run in record.runs and not self._workspace.has_file(path):
                    del self._files[path]
        for edit in list(self._edits):
            if edit.stale and edit.run == self._run and self._gone(edit):
                self._edits.discard(edit)

    def _gone(self, record: EditRecord) -> bool:
        """Whether nothing is left of the recorded edit; not if it was changed."""
        if record.op == "AddImport" and len(names := parts_of(record)) > 1:
            return all(self._gone(name) for name in names.values())
        op = op_of(record)
        try:
            source = self._workspace.read(record.path)
            if source is None:
                return True
            if op is None:
                return False
            backend = self._registry().backend_for(op)
            backend.validate(source, record.path)  # apply expects a file that parses
            return outcome_of(backend, source, op, missing_anchor=True) == "missing"
        except JoinwrightError:
            return False

    def _identity(self, record: EditRecord) -> str | None:
        return identity_of(self._registry(), record)

    def _name(self, record: EditRecord) -> str | None:
        """What a package's operation sets, if its backend can replace that (ADR-0038)."""
        op = op_of(record) if record.fields is not None else None
        if op is None:
            return None
        try:
            backend = self._registry().backend_for(op)
        except JoinwrightError:  # that package isn't installed any more
            return None
        return self._identity(record) if updates_by_identity(backend) else None

    def _sets(self, record: EditRecord, new: EditRecord, name: str) -> bool:
        """Whether ``record`` sets what ``new``, a package's, does: ``name``."""
        return _place(record) == _place(new) and self._name(record) == name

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
        batch = self._batch
        if batch is not None:
            if batch.made.get((self._run, real)) == content:
                return  # repeated once more, and others may have edited the file since
            if record is not None and self._run not in record.runs and existing != content:
                if record.stale and existing is None:
                    record = None  # nobody generates it any more, and it's gone
                elif not record.stale and not batch.held_file(real):
                    self.yielded.append(Yielded(real, content))
                    self._skipped_paths.add(real)  # its edits are the other run's business too
                    return
            batch.made[self._run, real] = content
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
            self._created_once.add(real)
        return not exists

    def _new(self, op_name: str, path: str, real: str, existing: str | None, new: str) -> None:
        if existing is None:  # F1
            self._marks[real] = (False, False)
            self._write(real, new)
        elif existing == new:  # F2: adopt it
            self._marks[real] = (True, False)
            self._claim(real)
            self.adopted += 1
        elif self._on_hand_edit == "overwrite":  # F3
            self._marks[real] = (True, True)
            self._write(real, new, replace_runs=True)
        else:
            hint = f"Move or delete {path} and run again, or run with --overwrite to replace it."
            alias = f" ({path!r} is a link to {real!r})" if real != path else ""
            self._conflicts.append(
                _Conflict(
                    real,
                    f"{op_name} {path!r}: the file already exists with different"
                    f" content{alias}, and joinwright won't overwrite it.",
                    hint + self._forgotten(),
                )
            )

    def _deleted(self, real: str, record: FileRecord, new: str) -> None:
        if self._restore:  # F8 with --restore
            self._marks[real] = (False, False)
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
        if self._batch is not None and (record.stale or self._batch.waiting.issuperset(others)):
            others = []  # they no longer write it, or have their say when they're repeated
        foreign = [run for run in others if run.generator != self._run.generator]
        if not foreign or self._on_hand_edit == "overwrite":  # F5: regenerate it
            # The other runs wrote the old content, so only this run wrote the new one.
            self._write(real, new, replace_runs=True)
            if others:
                self.warnings.append(f"updated {real}, last written by {_names(tuple(others))}.")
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
            editors = {
                edit.run
                for edit in self._edits
                if edit.path == real and edit.run != self._run and self._still_there(edit)
            }
            same = self._equivalent(real, existing, new)
            self._hand_edits.append(_HandEdit(real, real, same, editors=sorted_runs(editors)))

    def _equivalent(self, path: str, a: str, b: str) -> bool:
        for backend in self._registry().backends_for(path):  # first that can tell
            equivalent = getattr(backend, "equivalent", None)
            if callable(equivalent):
                return bool(equivalent(a, b))
        return False

    def _write(self, real: str, text: str, *, replace_runs: bool = False) -> None:
        if self._batch is not None and self._workspace.read(real) is not None:
            self._batch.rewritten[real] = self._batch.step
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
                self._plan.append(record_of(op, self._run))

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
        self._sources.setdefault(real, source or "")
        if real in self._written or source is None:  # a file this run writes, or no file
            if real in self._created_once and source is not None:
                new = self._marked(new, op, backend, source, outcome_of(backend, source, op))
            self._record(new, match)
            if source is not None:
                self._drop_others(new, op, backend, source)
            return op
        if match is not None and self._displaced(match, new, op):
            self._edits.discard(match)
            match = None
        if match is None:
            outcome = outcome_of(backend, source, op)
            if outcome != "there" and self._leaves(new, op):
                self.yielded.append(Yielded(real, record=new))
                return None
            if isinstance(op, AddImport) and outcome == "conflict":
                return op if self._replace_names(new, op, backend, source) else None
            if (
                outcome == "missing"
                and self._name(new) is not None
                and any(self._still_there(record) for record in self._others(new, op))
            ):
                outcome = "conflict"  # apply() would add a second one
            may_be_newer = outcome == "missing" or (
                outcome == "conflict" and new.fields is not None
            )
            if may_be_newer and self._replace_old(new, op, backend, source):
                return op
            updated = None
            if outcome == "conflict":
                updated = self._updated(self._others(new, op), op, backend, source)
                count = len(self.warnings)
                if not self._may_replace(op, new, backend, source):  # E3
                    return None
                if self._stops(updated, op, new, backend, count):
                    return None
                if self._name(new) is not None and not self._put(op, new, backend, source):
                    return None
            marked = self._marked(new, op, backend, source, outcome)
            if updated is not None:
                self.replaced[id(op)] = updated.text
                marked = replace(marked, code=updated.code.strip("\n"))
            self._record(marked, None)  # E1, E2
            if outcome != "there":
                self._drop_others(new, op, backend, source)
            if outcome == "there":
                self.adopted += self._batch is None
                return None
            return _replacing(op)
        old_op = op if _same(match, new) else op_of(match)
        assert old_op is not None  # recorded by the same kind of op
        # Before the recorded op, so that if a dependency doesn't suit the project, the warning
        # is about this requirement and not the recorded one (NotApplicableError).
        now = outcome_of(backend, source, op) if isinstance(op, AddDependency) else None
        old = outcome_of(backend, source, old_op, missing_anchor=True)
        if match.op != new.op and now == "there":
            old = "there"  # AddDependency finds what an AppendToArray's changed value became
        elif old == "conflict" and isinstance(old_op, AddDependency):
            old = "missing"  # its list is gone, or can't be added to any more
        elif (
            old == "missing"
            and isinstance(op, AddImport)
            and not match.removed
            and outcome_of(backend, source, op) == "conflict"
        ):
            old = "conflict"  # someone imported the name from elsewhere
        if old == "missing" and self._name(new) is not None and self._still_there(new):
            old = "conflict"  # changed by hand to the new version
        if old == "missing" and self._wiped(match, old_op, backend):
            self._record(self._put_back(new, match, op), match)
            return op
        if old == "missing":  # E6
            if self._restore:
                if isinstance(op, AddImport) and outcome_of(backend, source, op) == "conflict":
                    self._import_conflict(new, op, backend, source)
                    return None
                self._drop_others(new, op, backend, source)
            return self._removed(op, real, match, new)
        outcome = old if old_op is op else outcome_of(backend, source, op)
        if outcome == "missing" and self._name(new) is not None:
            outcome = "conflict"  # apply() would add a second one
        if (
            outcome == "there"
            and old_op is not op
            and new.fields is None
            and hasattr(backend, "update")
        ):
            return self._new_comments(match, new, op, backend, source)
        if old == "there" or outcome == "there" or self._on_hand_edit == "overwrite":
            if isinstance(op, AddImport) and outcome == "conflict":
                self._import_conflict(new, op, backend, source)
                return None
            updated = None
            if outcome == "conflict":
                updated = self._updated([match, *self._others(new, op)], op, backend, source)
                count = len(self.warnings)
                if not self._may_replace(op, new, backend, source, match):
                    return None
                if self._stops(updated, op, new, backend, count, match):
                    return None
                if self._name(new) is not None and not self._put(op, new, backend, source, match):
                    return None
            # E4, E5 when the hand edit is the new code
            carried = self._carried(new, match, op, source, outcome)
            if updated is not None:
                self.replaced[id(op)] = updated.text
                carried = replace(carried, code=updated.code.strip("\n"))
            self._record(carried, match)
            if outcome == "there":
                return None
            self._drop_others(new, op, backend, source)
            return _replacing(op)
        try:
            self._in_place(op, new, backend, source, match)
            reason = ""
        except (ConflictError, BackendError) as exc:
            reason = str(exc)
        updated = self._updated([match, *self._others(new, op)], op, backend, source)
        self._by_hand(op, new, backend, match, updated, reason=reason, also="also ")
        return None

    def _in_place(
        self,
        op: Operation,
        new: EditRecord,
        backend: EditBackend,
        source: str,
        match: EditRecord | None = None,
    ) -> str:
        """``source`` with ``op`` in the place of what it conflicts with.

        Raises:
            ConflictError: if that isn't possible.
            BackendError: if a package's backend didn't do it.
        """
        if self._name(new) is None:
            return backend.apply(source, _replacing(op))
        known = [*([match] if match is not None else []), *self._others(new, op)]
        there = [record for record in known if is_in(self._registry(), record, source)]
        old = next((op_of(record) for record in (*there, *known[:1])), op)
        return self._replaced(source, old, op, new, backend)

    def _replaced(
        self,
        source: str,
        old: Operation | None,
        op: Operation,
        new: EditRecord,
        backend: EditBackend,
    ) -> str:
        """What a package's ``replace()`` returns, if that has ``op`` in it.

        Raises:
            ConflictError: if the backend says it can't, or if the file has something else as well.
            BackendError: if the backend didn't do it.
        """
        what = self._label(new.path, new, op, backend).removeprefix(f"{new.path}: ")
        failed = f"the {backend.name} edit backend didn't replace {what} in {new.path}"
        once = f"Keep one {what} in {new.path} and run again."
        try:
            text = str(backend.replace(source, old, op))  # type: ignore[attr-defined]
        except ConflictError:  # the only one it should raise
            raise
        except Exception as exc:  # e.g. it looked for the old one, which was changed by hand
            raise BackendError(f"{failed}: {describe_exception(exc)}") from exc
        try:
            done = backend.apply(text, op) == text
        except ConflictError as exc:
            if text == source:  # or the first of several was the new version already
                raise BackendError(
                    f"{failed}: its replace() returned the file as it was",
                    hint=f"If it's there more than once: {once[0].lower()}{once[1:]}",
                ) from exc
            raise ConflictError(
                f"{exc}. Replacing it wouldn't help, since {new.path} may have {what} more than"
                " once",
                hint=once,
            ) from exc
        if not done:
            raise BackendError(
                f"{failed}: its replace() has to return the file with the new version in it"
            )
        return text

    def _put(
        self,
        op: Operation,
        new: EditRecord,
        backend: EditBackend,
        source: str,
        match: EditRecord | None = None,
    ) -> bool:
        """Put ``op``, a package's, in the place of what's there, or collect why it can't be."""
        try:
            self.replaced[id(op)] = self._in_place(op, new, backend, source, match)
        except ConflictError as exc:
            self._conflicts.append(
                _Conflict(
                    self._label(new.path, new, op, backend),
                    str(exc),
                    exc.hint or f"Change {new.path} and run again.",
                    note=f"\n    {exc}",
                    edit=True,
                    replaceable=False,
                )
            )
            return False
        return True

    def _by_hand(
        self,
        op: Operation,
        new: EditRecord,
        backend: EditBackend,
        match: EditRecord | None,
        updated: Updated | None,
        *,
        reason: str = "",
        also: str = "",
    ) -> None:
        """Keep what was changed by hand, or collect it for :meth:`check` (E5).

        Args:
            op: The new version.
            new: Its record.
            backend: The backend for it.
            match: What this run has recorded, if it has.
            updated: What would happen to the comments, if the backend can tell.
            reason: Why --overwrite can't replace it, if it can't.
            also: ``"also "`` if the code was changed, and not only comments.
        """
        label = self._label(new.path, new, op, backend)
        if self._on_hand_edit == "keep":
            self.kept.append(Kept(new.path, label.partition(": ")[2], "changed by hand"))
            self.warnings.append(
                f"kept your changes to {label} instead of joinwright's new version."
            )
            if match is not None:
                self._record(replace(match, removed=False, stale=False), match)
            return
        notes: tuple[str, ...] = ()
        regions = above = ""
        lost: tuple[str, ...] = ()
        if updated is not None:
            fillers = {name: self._fillers(new.path, name) for name, _ in updated.decision.regions}
            notes = _dropped(updated, fillers, "The update would ", also)
            name = label.partition(": ")[2].partition(" (InsertInto")[0]
            regions = _keep_regions(updated, name, self._run.generator, code_changed=bool(also))
            if not also:  # putting them back wouldn't help if the code was changed by hand too
                lost, above = updated.decision.lost, _above(updated, name)
        self._hand_edits.append(
            _HandEdit(
                label,
                new.path,
                edit=True,
                reason=reason,
                notes=notes,
                regions=regions,
                lost=lost,
                above=above,
            )
        )

    # --- comments (ADR-0037) -------------------------------------------------------------

    def _fillers(self, path: str, region: str) -> tuple[RunKey, ...]:
        """The runs that fill a region."""
        return sorted_runs(
            {
                edit.run
                for edit in self._edits
                if edit.path == path
                and edit.op == "ReplaceRegion"
                and edit.anchor is not None
                and edit.anchor.get("id") == region
            }
        )

    def _updated(
        self, records: Sequence[EditRecord], op: Operation, backend: EditBackend, source: str
    ) -> Updated | None:
        """``source`` with ``op`` in the place of what's in ``records``, if the backend can."""
        update = getattr(backend, "update", None)  # not a package's method of that name
        if not callable(update) or is_from_package(op):
            return None
        # An error mustn't count as "no comments in the way", so it isn't caught.
        found: Updated | None = update(source, [op_of(record) for record in records], op)
        return found

    def _stops(
        self,
        updated: Updated | None,
        op: Operation,
        new: EditRecord,
        backend: EditBackend,
        warnings: int,
        match: EditRecord | None = None,
    ) -> bool:
        """Whether comments that nobody recorded are in the way of an update, which is collected.

        Then only the first ``warnings`` stay, since the definition isn't updated.
        """
        if updated is None or self._on_hand_edit == "overwrite":
            return False
        if not updated.decision.lost and not updated.decision.regions:
            return False
        del self.warnings[warnings:]
        self._by_hand(op, new, backend, match, updated)
        return True

    def _new_comments(
        self,
        match: EditRecord,
        new: EditRecord,
        op: Operation,
        backend: EditBackend,
        source: str,
    ) -> Operation | None:
        """Write ``op``, whose code is in the file, if its comments changed and may be written.

        If they may not, the manifest says what's in the file, and not what ``op`` would write.
        """
        same_code = bool(backend.same_code(op_of(match), op))  # type: ignore[attr-defined]
        others = self._sharing(new, op, backend)
        updated = self._updated([match, *others], op, backend, source)
        plain = replace(match, removed=False, stale=False)
        if updated is None:
            self._record(
                plain if same_code else self._carried(new, match, op, source, "there"), match
            )
            return None
        foreign = any(record.run.generator != self._run.generator for record in others)
        if updated.decision.writes and not foreign and updated.text != source:
            carried = self._carried(new, match, op, source, "missing")
            self._record(replace(carried, code=updated.code.strip("\n")), match)
            self.replaced[id(op)] = updated.text
            return _replacing(op)
        if updated.decision.there or not updated.decision.changed:
            self._record(self._carried(new, match, op, source, "there"), match)
        elif same_code:
            self._record(plain, match)
        else:
            carried = self._carried(new, match, op, source, "there")
            self._record(replace(carried, code=updated.left), match)
        return None

    def _sharing(self, new: EditRecord, op: Operation, backend: EditBackend) -> list[EditRecord]:
        """Other runs' records of the same definition, or of a statement with the same code."""
        if self._identity(new) is not None:
            return [record for record in self._others(new, op) if not record.stale]
        return [
            record
            for record in sorted(self._edits, key=EditRecord.sort_key)
            if record.run != self._run
            and not record.stale
            and _place(record) == _place(new)
            and backend.same_code(op_of(record), op)  # type: ignore[attr-defined]
        ]

    # --- replacing what the generator changed (ADR-0034) ---------------------------------

    def _planned(self, record: EditRecord) -> bool:
        """Whether this run still makes ``record``."""
        return any(self._overlaps.covers(plan, record) for plan in self._in_plan(record.path))

    def _in_plan(self, path: str) -> list[EditRecord]:
        real = self._workspace.real_path
        return [replace(plan, path=path) for plan in self._plan if real(plan.path) == path]

    def _holders(self, old: EditRecord) -> list[EditRecord]:
        """Other runs' entries that ``old``, which this run no longer makes, is part of."""
        return [
            record
            for record in sorted(self._edits, key=EditRecord.sort_key)
            if record.run != self._run
            and record.op == old.op
            and not record.stale
            and not record.removed
            and self._overlaps.covers(record, old)
        ]

    def _in_other_code(self, old: EditRecord) -> bool:
        """Whether ``old`` is also part of a larger edit that's still made."""
        return any(
            record.path == old.path
            and not record.stale
            and record.op in ("InsertInto", "ReplaceRegion")
            and not self._overlaps.covers(record, old)
            and (old.code or "") in (record.code or "")
            for record in {*self._edits, *self._in_plan(old.path)}
            if record.run != self._run or self._planned(record)
        )

    def _may_take(self, holders: list[EditRecord], *, foreign: bool) -> bool:
        """Whether this run may replace what ``holders`` have too: other setups' only.

        In ``regenerate``, those whose turn is still to come don't count: they have their say then.
        That goes for another generator's with ``foreign``.
        """
        if self._batch is None:
            return all(record.run.generator == self._run.generator for record in holders)
        return all(
            record.run in self._batch.waiting
            and (foreign or record.run.generator == self._run.generator)
            for record in holders
        )

    def _took(self, old: EditRecord, holders: list[EditRecord]) -> None:
        """Warn that ``old``, which this run replaced, was made by ``holders`` too."""
        if holders and self._batch is None:
            what = what_is(self._registry(), old)
            runs = sorted_runs({record.run for record in holders})
            self.warnings.append(f"updated {what} in {old.path}, also set by {_names(runs)}.")

    def _replace_old(
        self, new: EditRecord, op: Operation, backend: EditBackend, source: str
    ) -> bool:
        """Put ``op``, a new statement or requirement, in the place of the old version of it.

        Returns whether there was one, and only one, that could be replaced.
        """
        old = self._old_version(new, backend)
        if old is None or self._in_other_code(old) or not self._still_there(old):
            return False
        holders = self._holders(old)
        if not self._may_take(holders, foreign=False):
            return False
        old_op = op_of(old)
        assert old_op is not None  # it was compared
        try:
            if new.fields is not None:
                text = self._replaced(source, old_op, op, new, backend)
            else:
                text = backend.replace(source, old_op, op)  # type: ignore[attr-defined]
        except BackendError:
            raise
        except JoinwrightError:
            return False
        self.replaced[id(op)] = text
        updated = self._updated([old], op, backend, source)
        if updated is not None:
            new = replace(new, code=updated.code.strip("\n"))
        self._took(old, holders)
        self._edits.difference_update(holders)
        self._record(replace(new, adopted=old.adopted, replaced=bool(old.adopted)), old)
        return True

    def _old_version(self, new: EditRecord, backend: EditBackend) -> EditRecord | None:
        """The entry that ``new`` is a new version of, if it's clear which is."""
        if new.fields is None and new.op not in ("InsertInto", "AppendToArray"):
            return None
        if not hasattr(backend, "replace") or self._name(new) is not None:
            return None

        def same(old: EditRecord, new: EditRecord) -> bool:
            if _spot(old) != _spot(new):
                return False
            if new.op == "AppendToArray":
                return same_package(old, new)
            one, other = op_of(old), op_of(new)
            same_thing = getattr(backend, "same_thing", None)
            if not callable(same_thing) or one is None or other is None:
                return False
            return bool(same_thing(one, other))

        own = [record for record in self._edits if record.run == self._run]
        source = self._sources[new.path]
        olds = [
            record
            for record in own
            if same(record, new)
            and is_in(self._registry(), record, source)
            and not self._planned(record)
        ]
        if len(olds) != 1:
            return None
        news = {
            plan
            for plan in self._in_plan(new.path)
            if same(olds[0], plan)
            and not is_in(self._registry(), plan, source)
            and not any(self._overlaps.covers(record, plan) for record in self._before & set(own))
        }
        return olds[0] if news == {new} else None

    def _replace_names(
        self, new: EditRecord, op: AddImport, backend: EditBackend, source: str
    ) -> bool:
        """Take the names that ``op`` imports from the imports that this run made before.

        Returns whether ``op`` can be made then. If not, the conflict is collected.
        """
        wanted = bound_by(new)
        others = [plan for plan in self._in_plan(new.path) if plan != new]
        olds = []
        for record in sorted(self._edits, key=EditRecord.sort_key):
            for name, part in bound_by(record).items():
                if (
                    record.run == self._run
                    and record.path == new.path
                    and name in wanted
                    and not self._overlaps.marks(record, part)  # the user's
                    and self._still_there(part)
                    and not any(self._overlaps.covers(plan, part) for plan in others)
                    and not self._in_other_code(part)
                    and self._may_take(self._holders(part), foreign=True)
                ):
                    olds.append(part)
        text = source
        try:
            for part in olds[1:]:
                text = backend.remove(text, op_of(part))  # type: ignore[attr-defined]
            without = backend.remove(text, op_of(olds[0])) if olds else text  # type: ignore[attr-defined]
        except (AttributeError, ConflictError):
            olds, without = [], source
        outcome = outcome_of(backend, without, op)
        if outcome == "conflict":
            self._import_conflict(new, op, backend, without)
            return False
        self.replaced[id(op)] = backend.replace(text, op_of(olds[0]), op)  # type: ignore[attr-defined]
        marked = self._marked(new, op, backend, without, outcome)
        for part in olds:
            self._took(part, self._holders(part))
            for record in list(self._edits):  # also those that are no longer generated
                if not record.removed and self._overlaps.covers(record, part):
                    self._edits.discard(record)
                    left = without_names(record, part)
                    self._edits.update([left] if left is not None else [])
        self._record(marked, None)
        return True

    def _import_conflict(
        self, new: EditRecord, op: AddImport, backend: EditBackend, source: str
    ) -> None:
        """Collect the conflict of an import with what one of its names means in the file."""
        try:
            backend.apply(source, op)
        except ConflictError as exc:
            message, hint = str(exc), exc.hint or f"Change {new.path} and run again."
        name = next(  # the one that the message is about
            name
            for name, part in bound_by(new).items()
            if (wanted := op_of(part)) and outcome_of(backend, source, wanted) == "conflict"
        )
        makers = [
            record.run
            for record in sorted(self._edits, key=EditRecord.sort_key)
            if record.path == new.path
            and record.run != self._run
            and not record.stale
            and (found := bound_by(record).get(name)) is not None
            and not self._overlaps.marks(record, found)
            and self._still_there(found)
        ]
        if makers:
            other = makers[0].generator != self._run.generator
            maker = "a different generator" if other else "another run"
            what, so, rest = message.partition(", so the code")
            message = f"{what}, made by {maker} ({makers[0].describe()}){so}{rest}"
            generators = "generators" if other else "generator"
            hint = f"Rename one of the two in the {generators} and run again."
            if other and self._batch is None:
                hint = (
                    "If both generators have a new version, 'joinwright regenerate' repeats them"
                    f" together. Otherwise, {hint[0].lower()}{hint[1:]}"
                )
        self._conflicts.append(
            _Conflict(
                self._label(new.path, new, op, backend),
                message,
                f"{hint} --overwrite can't replace it.",
                note=f"\n    {message}",
                edit=True,
                replaceable=False,
            )
        )

    def _marked(
        self, new: EditRecord, op: Operation, backend: EditBackend, source: str, outcome: Outcome
    ) -> EditRecord:
        """``new``, which this run had no record of, with what was there before (ADR-0033).

        What another record covers wasn't, unless that one says so.
        """
        if is_dependency(new):
            return new
        covering = [record for record in self._edits if not record.removed]

        def was_there(part: EditRecord) -> bool:
            found = [record for record in covering if self._overlaps.covers(record, part)]
            if not found and outcome == "conflict" and (name := self._name(part)):
                found = [record for record in covering if self._sets(record, part, name)]
            return not found or any(self._overlaps.marks(record, part) for record in found)

        if isinstance(op, ReplaceRegion):
            same = [record for record in covering if self._overlaps.covers(record, new)]
            markers = any(record.adopted == (MARKERS,) for record in same)
            if outcome == "missing" and not same:  # empty, or not there at all
                markers = has_markers(source, op.region_id)
            if markers or outcome == "missing":
                return replace(new, adopted=(MARKERS,) if markers else False)
        replaced = outcome == "conflict"  # and --overwrite, or else the run stops
        parts = parts_of(new)
        if replaced and isinstance(op, SetKey):
            inside = SetKey(op.path, (*op.keys, FENCE), 0)
            if outcome_of(backend, source, inside) == "conflict":  # it wasn't a table
                parts = {}
        if not parts:
            there = outcome != "missing" and was_there(new)
            return replace(new, adopted=there, replaced=there and replaced)
        found = {}
        for name, part in parts.items():
            part_op = op_of(part)
            assert part_op is not None  # a part of one of joinwright's own
            state = outcome_of(backend, source, part_op)
            if state != "missing" and was_there(part):
                found[name] = state
        return replace(
            new,
            adopted=len(found) == len(parts) or tuple(sorted(found)) or False,
            replaced="conflict" in found.values(),
        )

    def _carried(
        self, new: EditRecord, match: EditRecord, op: Operation, source: str, outcome: Outcome
    ) -> EditRecord:
        """``new``, which takes over from ``match``, with its marks."""
        adopted, replaced = match.adopted, match.replaced
        if is_dependency(new):
            return new
        if not adopted:
            others = [
                record
                for record in self._others(new, op)
                if record.adopted and record.fields == match.fields
            ]
            if outcome == "there" or not others:
                return new
            adopted = others[0].adopted
        if adopted == (MARKERS,):
            return replace(new, adopted=adopted, replaced=replaced)
        parts = parts_of(new)
        names = tuple(parts_of(match)) if isinstance(adopted, bool) else adopted
        if not parts or not names:
            return replace(new, adopted=True, replaced=replaced or outcome != "there")
        kept = tuple(sorted(name for name in names if name in parts))
        changed = any(not is_in(self._registry(), parts[name], source) for name in kept)
        return replace(
            new,
            adopted=len(kept) == len(parts) or kept or False,
            replaced=bool(kept) and (replaced or changed),
        )

    def _put_back(self, new: EditRecord, match: EditRecord, op: Operation) -> EditRecord:
        """``new``, which is in the file no more: only a region's markers may be the user's."""
        source = self._workspace.read(new.path) or ""
        if match.adopted == (MARKERS,) and isinstance(op, ReplaceRegion):
            return replace(new, adopted=has_markers(source, op.region_id) and (MARKERS,))
        return new

    def leave_out(self, op: Operation, backend: EditBackend) -> None:
        """Leave ``op`` out of this run: it doesn't suit the project (NotApplicableError).

        It isn't recorded, so it's tried again on every run. An earlier record of it stays,
        since the generator still wants the edit.
        """
        new = replace(record_of(op, self._run), path=self._workspace.real_path(op.path))
        if new not in self._before:
            self._edits.discard(new)
        match = self._match(new, op, backend)
        if match is not None:
            self._touched.add(match)

    def _others(self, new: EditRecord, op: Operation) -> list[EditRecord]:
        """Other runs' records of the value, region or definition that ``op`` sets."""
        if isinstance(op, InsertInto | SetKey | ReplaceRegion):
            name = self._identity(new)
        else:
            name = self._name(new)
        if name is None:
            return []

        return [
            record
            for record in sorted(self._edits, key=EditRecord.sort_key)
            if record.run != self._run
            and _place(record) == _place(new)
            and self._identity(record) == name
        ]

    def _displaced(self, match: EditRecord, new: EditRecord, op: Operation) -> bool:
        """Whether another run has replaced what this run recorded in ``match``.

        joinwright 0.1.0 left the replaced run's record, which looks like a hand edit.
        """
        others = self._others(new, op)
        if match.fields is not None and self._gone(match):
            return False  # another run's is next to it, and this one was removed by hand
        return (
            any(self._still_there(record) for record in others)
            and not self._still_there(match)
            and not match.removed
        )

    def _leaves(self, new: EditRecord, op: Operation) -> bool:
        """Whether this repeated run leaves what ``op`` sets to another run, which holds it."""
        if self._batch is None or all(record.stale for record in self._others(new, op)):
            return False
        return not self._held(new)

    def _held(self, new: EditRecord) -> bool:
        """Whether this run held what ``new`` sets before the first run of the batch."""
        batch = self._batch
        assert batch is not None
        name = self._identity(new)
        return any(
            record.run == batch.current
            and _place(record) == _place(new)
            and self._identity(record) == name
            and is_in(self._registry(), record, batch.original(record.path))
            for record in batch.start.edits
        )

    def _wiped(self, match: EditRecord, op: Operation, backend: EditBackend) -> bool:
        """Whether an earlier run of the batch removed this edit by replacing the whole file."""
        batch = self._batch
        if batch is None or match.removed or match.path not in batch.rewritten:
            return False
        if batch.previous is not None and batch.rewritten[match.path] > batch.previous:
            return True  # this run made or found it earlier in the batch
        original = batch.original(match.path) or ""
        try:
            backend.validate(original, match.path)
            return outcome_of(backend, original, op, missing_anchor=True) != "missing"
        except JoinwrightError:
            return True  # it didn't parse, so nothing says that the edit was removed

    def is_open(self, yielded: Yielded) -> bool:
        """Whether the run that left ``yielded`` to another one should be repeated once more.

        That's so if in the end both want the same, or the other run no longer makes it. Call it
        on a new :class:`Regeneration`, after every run of the batch.
        """
        if yielded.record is None:
            file = self._files.get(yielded.path)
            wanted = self._workspace.read(yielded.path) == yielded.content
            return wanted or file is None or file.stale
        op = op_of(yielded.record)
        assert op is not None  # only built-in ops are left to others
        others = self._others(yielded.record, op)
        return self._still_there(yielded.record) or all(record.stale for record in others)

    def _may_replace(
        self,
        op: Operation,
        new: EditRecord,
        backend: EditBackend,
        source: str,
        match: EditRecord | None = None,
    ) -> bool:
        """Whether ``op`` may replace the different value that's in the file.

        It may with ``--overwrite``, with a warning if other runs set it. Otherwise it depends on
        who set the value (ADR-0030): this run (``match``) alone; other setups of the same
        generator, with a warning; or anyone else, which is a conflict, collected here.
        """
        holders = [record for record in self._others(new, op) if self._still_there(record)]
        if match is not None and match.fields is not None and self._still_there(match):
            holders = [r for r in holders if r.fields == match.fields]  # others have their own
        if self._batch is not None and holders:
            # Those that no longer make it don't count, nor those that are still to be repeated:
            # they have their say then.
            waiting = self._batch.waiting
            holders = [r for r in holders if not r.stale and r.run not in waiting]
            if not holders:
                return True
        overwrite = self._on_hand_edit == "overwrite"
        if not holders and (match is not None or overwrite):
            return True
        runs = sorted_runs({record.run for record in holders})
        foreign = tuple(run for run in runs if run.generator != self._run.generator)
        if holders and (overwrite or (not foreign and self._setup.identity is not None)):
            what = self._label(new.path, new, op, backend).removeprefix(f"{new.path}: ")
            self.warnings.append(f"updated {what} in {new.path}, last set by {_names(runs)}.")
            return True
        self._conflict(op, new.path, new, backend, source, foreign or runs, match is not None)
        return False

    def _drop_others(
        self, new: EditRecord, op: Operation, backend: EditBackend, source: str
    ) -> None:
        """Drop other runs' records of what ``op`` replaces: only this run wrote what's there."""
        others = self._others(new, op)
        if not others:
            return
        try:
            text = self.replaced.get(id(op)) if new.fields is not None else None
            if text is None:
                text = backend.apply(source, _replacing(op))
        except JoinwrightError:
            return  # applying it for real raises the same error
        for record in others:
            other = op_of(record)
            if other is None or outcome_of(backend, text, other, missing_anchor=True) != "there":
                self._edits.discard(record)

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
        if name := self._name(new):
            own = [r for r in self._edits if r.run == new.run and self._sets(r, new, name)]
            if not own:
                return None
            there = {record for record in own if self._still_there(record)}
            if there and self._still_there(new):
                return None  # the file has both already, so the old one isn't updated
            return min(own, key=lambda r: (r not in there, r.stale, r.sort_key()))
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
        same_code = getattr(backend, "same_code", None)
        if name is None and callable(same_code):  # other comments
            planned = self._in_plan(new.path)
            found = [
                r
                for r in candidates
                if same_code(op_of(r), op) and not any(_same(r, plan) for plan in planned)
            ]
            if len(found) == 1:
                return found[0]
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
            self._record(self._put_back(new, match, op), match)
            return op
        what = what_is(self._registry(), match)
        self.skipped.append(Skipped(real, what, "removed by hand"))
        if not match.removed:
            self.warnings.append(
                f"skipped an edit removed by hand from {real}: {what}. Run with --restore to"
                " put it back."
            )
        self._record(replace(match, removed=True, stale=False), match)
        return None

    def _conflict(
        self,
        op: Operation,
        real: str,
        new: EditRecord,
        backend: EditBackend,
        source: str,
        runs: tuple[RunKey, ...],
        both: bool,
    ) -> None:
        """Collect the conflict of ``op`` with what's in the file.

        Args:
            runs: The other runs that set what's there, if any did.
            both: Whether this run had set it as well.
        """
        try:
            backend.apply(source, op)
            # A package's, which would add a second one.
            raise ConflictError(f"{self._label(real, new, op, backend)} has another value")
        except ConflictError as exc:
            if runs:
                what = str(exc).partition(", and joinwright")[0]
                updated = self._updated(self._others(new, op), op, backend, source)
                notes: tuple[str, ...] = ()
                if updated is not None:
                    regions = [name for name, _ in updated.decision.regions]
                    fillers = {name: self._fillers(real, name) for name in regions}
                    notes = _dropped(updated, fillers, "--overwrite would ")
                self._conflicts.append(
                    _Conflict(
                        self._label(real, new, op, backend),
                        "\n".join([f"{what}: {self._setters(runs, both)}.", *notes]),
                        self._way_out(runs, both),
                        note="\n    ".join([f" (set by {_names(runs)})", *notes]),
                        edit=True,
                        ours=self._way_out(runs, both),
                    )
                )
                return
            forgotten = self._forgotten()
            replaceable = True
            try:
                self._in_place(op, new, backend, source)
            except BackendError:
                replaceable = False
            except ConflictError as reason:
                replaceable = False
                if self._name(new) is not None:
                    exc = reason
            hint = exc.hint or f"Change {real} and run again."
            if replaceable:
                hint = hint.removesuffix(".") + ", or run with --overwrite to replace it."
                hint += forgotten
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

    def _forgotten(self, *, several: bool = False) -> str:
        """A sentence for a conflict with something that nobody is recorded for.

        For a run that's recorded itself, it may be from a run that was dropped.
        """
        if self._run not in self._recorded:
            return ""
        what, it = ("they're", "them") if several else ("it's", "it")
        return (
            f" If {what} from a run that was dropped with 'joinwright forget', --overwrite lets"
            f" this run have {it}."
        )

    def _setters(self, runs: tuple[RunKey, ...], both: bool) -> str:
        if both:
            return f"this run and {_names(runs)} both set it"
        if runs[0].generator != self._run.generator:
            return f"another generator, {_names(runs)}, set it"
        return f"{'an earlier run' if len(runs) == 1 else 'earlier runs'}, {_names(runs)}, set it"

    def _way_out(self, runs: tuple[RunKey, ...], both: bool) -> str:
        """What to do about a value that ``runs`` set as well."""
        name = self._run.generator
        if self._batch is not None:
            return (
                "Two recorded runs want something different here. Run with --overwrite to let the"
                " last one have it; from then on, the others leave it alone."
            )
        if runs[0].generator != name:
            return "Run with --overwrite to replace it with this run's output."
        if both:
            return (
                f"If {name} itself changed, 'joinwright regenerate {name}' updates every run of it."
                " If only this run should change, use --overwrite to take this over; it's then"
                " recorded for this run only."
            )
        recorded = [run for run in self._recorded if run.generator == name]
        identity = (
            f"add identity= to the @generator of {name} and run again: identity=() for one setup"
            " per project, or the names of the options that make a separate one."
        )
        if len(recorded) == 1:  # with more, regenerate's flags couldn't choose one
            replaces = (
                f"If it does, change that run with 'joinwright regenerate {name}' and the flags to"
                f" change. Or {identity}\n"
            )
        else:
            replaces = f"If it does, {identity}\n"
        return (
            f"joinwright can't tell whether this run replaces the earlier one, because {name}"
            " doesn't say which options make a separate setup.\n"
            f"{replaces}"
            "If both should stay, run with --overwrite to take this over; it's then recorded for"
            " this run only. (--dry-run --overwrite shows what it replaces.)"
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

    def _still_there(self, record: EditRecord) -> bool:
        """Whether the recorded edit is in the file as recorded, after this run's edits."""
        try:
            return is_in(self._registry(), record, self._workspace.read(record.path))
        except JoinwrightError:
            return False

    def check(self, misplaced: Sequence[Blocked] = ()) -> None:
        """Stop the run if it found hand edits or conflicts, listing them all.

        Args:
            misplaced: The definitions that can't be updated, since they need something below them.

        Raises:
            HandEditError: if a file was changed by hand (with any conflicts).
            ConflictError: if there are only conflicts.
        """
        try:
            self._check()
        except (HandEditError, ConflictError) as exc:
            if misplaced:
                other = misplaced_error(misplaced)
                exc.args = (f"{str(exc).removesuffix(_NOTHING_WRITTEN).rstrip()}\n{other}",)
                exc.hint = "\n".join(filter(None, [exc.hint, other.hint]))
            raise
        if misplaced:
            raise misplaced_error(misplaced)

    def _check(self) -> None:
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
                if item.editors:
                    lines.append(f"    {_names(item.editors)} edits this file as well.")
                if item.reason:
                    lines.append(f"    {item.reason}")
                lines += [f"    {note}" for note in item.notes]
        if conflicts:
            one = len(conflicts) == 1
            if any(conflict.ours for conflict in conflicts):
                lines.append(
                    f"{len(conflicts)} {'conflict' if one else 'conflicts'} with what this run"
                    " didn't write:"
                )
            elif any(conflict.edit for conflict in conflicts):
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
        lines.append(_NOTHING_WRITTEN)
        message = "\n".join(lines)
        by_hand = (
            "Fix the conflicts that have a reason below them by hand and run again;"
            " --overwrite can't replace those."
        )
        fixable = all(conflict.replaceable for conflict in conflicts)
        ours = list(dict.fromkeys(conflict.ours for conflict in conflicts if conflict.ours))
        if not hand and fixable and ours:
            raise ConflictError(message, hint="\n".join(ours))
        if not hand:
            raise ConflictError(
                message,
                hint="Move or delete them and run again, or run with --overwrite to replace them."
                + self._forgotten(several=True)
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
        ways = list(dict.fromkeys(item.regions for item in hand if item.regions))
        if commented := [item for item in hand if item.lost]:
            ways.append(_keep_comments(commented))
        if ways and fixable:
            if len(hand) + len(conflicts) > 1 and any("--overwrite" in way for way in ways):
                ways.append("--overwrite replaces everything listed above.")
            hint = "\n".join([hint, *ways])
        if any(item.editors for item in hand):
            hint += (
                "\njoinwright can't tell another run's edits from changes made by hand. A generator"
                " should create a file that others edit with CreateOnce."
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
            adopted, replaced = self._marks.get(real, (False, False))
            if real not in self._marks and old is not None:
                adopted = old.adopted
                replaced = old.replaced or (adopted and real in self._written)
            files[real] = FileRecord(
                real, hash_text(text), sorted_runs(runs), adopted=adopted, replaced=replaced
            )
        stale_files = set()
        for path, record in list(files.items()):
            if self._run not in record.runs or path in self._produced:
                continue
            others = tuple(run for run in record.runs if run != self._run)
            if others:  # another run still writes it
                files[path] = replace(record, runs=others)
            elif record.stale:
                stale_files.add(path)
            elif (record.adopted and not record.replaced) or not self._workspace.has_file(path):
                del files[path]
            else:
                files[path] = replace(record, stale=True)
                self.stale.append(Stale(files[path], path))
                stale_files.add(path)
        self._finish_edits(stale_files)
        return Manifest(files, tuple(self._edits))

    def _finish_edits(self, stale_files: set[str]) -> None:
        """Mark the edits this run no longer makes, and drop what others cover."""
        own = {edit for edit in self._edits if edit.run == self._run and edit not in self._touched}
        gone = {edit for edit in own if not edit.stale}
        live = [
            edit for edit in self._edits if not edit.stale and not edit.removed and edit not in gone
        ]
        for edit in own:  # what this run set before, if that's what it updated
            name = self._name(edit)
            if name is None or self._still_there(edit):
                continue
            if any(self._sets(other, edit, name) for other in live if other.run == self._run):
                self._edits.discard(edit)
                gone.discard(edit)
        generated = self._written - self._created_once
        for edit in sorted(self._edits, key=EditRecord.sort_key):
            if edit in gone:
                self._edits.discard(edit)
                # A file that this run writes is written without it.
                if edit.path in generated or self._gone(edit):
                    continue
                left = joined(self._overlaps.left_of(edit, live))
                if not left:
                    continue
                stale = replace(edit, stale=True, removed=False)
                self._edits.add(stale)
                if edit.path not in stale_files:
                    self.stale += [
                        Stale(stale, f"{edit.path}: {what_is(self._registry(), part)}")
                        for part in left
                    ]
            elif edit.stale and not self._overlaps.left_of(edit, live):
                self._edits.discard(edit)
        for edit in live:  # other runs' edits that are now in the file itself
            if (
                edit.path in generated
                and edit.run != self._run
                and not edit.adopted
                and not is_dependency(edit)
                and is_in(self._registry(), edit, self._produced[edit.path])
            ):
                self._edits.discard(edit)
                self._edits.add(replace(edit, adopted=True))


_NOTHING_WRITTEN = "Nothing was written."


def misplaced_error(misplaced: Sequence[Blocked]) -> ConflictError:
    """The error for definitions that need something below them, and can't move there."""
    count = "1 definition" if len(misplaced) == 1 else f"{len(misplaced)} definitions"
    lines = [f"{count} can't be updated:", *(f"  {item.message}" for item in misplaced)]
    return ConflictError(
        "\n".join([*lines, _NOTHING_WRITTEN]),
        hint="\n".join(dict.fromkeys(item.hint for item in misplaced)),
    )


def _dropped(
    updated: Updated, fillers: Mapping[str, tuple[RunKey, ...]], would: str, also: str = ""
) -> tuple[str, ...]:
    """What an update would drop, a line for each region and comment (ADR-0037)."""
    lines = []
    for name, _ in updated.decision.regions:
        runs = fillers[name]
        by = f", which {_names(runs)} {'fills' if len(runs) == 1 else 'fill'}" if runs else ""
        lines.append(f"{would}drop the region {name!r}{by}.")
    for comment in updated.decision.lost:
        text = " ".join(comment.split())
        lines.append(f"{would}{also}drop a comment that joinwright has no record of: {text}")
    return tuple(lines)


def _keep_regions(updated: Updated, name: str, generator: str, *, code_changed: bool) -> str:
    """How to have an update and keep the regions it would drop, for the hint (ADR-0037).

    Args:
        updated: What the update would do.
        name: The definition, e.g. ``"function 'g'"``.
        generator: The generator that updates it.
        code_changed: Whether the code was changed by hand too. Putting that back wouldn't help.
    """
    regions = updated.decision.regions
    if any(code for _, code in regions):
        return (
            f"{generator} generates all of {name}, so a region with code in it stops every run."
            f" Move the region out of it, or change {generator} so that it no longer updates it."
        )
    if not regions or code_changed:
        return ""
    what = "region" if len(regions) == 1 else "regions"
    its = f"{'its' if len(regions) == 1 else 'their'} markers and what's between them"
    return (
        f"To have the update and keep the {what}, run with --overwrite, and then put the"
        f" {what} back in {name}, with {its}."
    )


def _above(updated: Updated, name: str) -> str:
    """What a comment in a definition has to go above, so that updates keep it."""
    if updated.decorated and updated.commented:
        return f"{name}, its decorators and any comment right above those"
    if updated.decorated:
        return f"{name} and its decorators"
    if updated.commented:
        return f"{name} and the comment right above it"
    return name


def _keep_comments(items: Sequence[_HandEdit]) -> str:
    """How to have the updates and keep the comments they would drop, for the hint (ADR-0037)."""
    lost = [comment for item in items for comment in item.lost]
    one = len(lost) == 1
    what, it, belong = (
        ("comment", "it", "it belongs") if one else ("comments", "them", "they belong")
    )
    example = "# noqa" if lost[0].startswith("#") else "// @ts-expect-error"
    about = "it isn't about one line" if one else "they aren't about one line"
    places = list(dict.fromkeys(item.above for item in items))
    if len(places) == 1:
        place = f"above {places[0]}"
    else:
        place = f"above the one they're in ({'; '.join(places)})"
    return (
        f"To have the update and keep the {what}, either\n"
        f"- run with --overwrite, and then put the {what} back where {belong}, or\n"
        f"- if {about}, as {example} is, move {it} {place}, and run again."
    )


def _place(record: EditRecord) -> tuple[object, ...]:
    """Where a value, region or definition is, with :meth:`Regeneration._identity`."""
    # A region is the same one in any comment syntax, and a definition at any position.
    anchor = None if record.op == "ReplaceRegion" else record.anchor
    return (record.path, record.op, record.key, anchor)


def _spot(record: EditRecord) -> tuple[object, ...]:
    """Where an edit was put: only a statement from the same spot is replaced."""
    return (record.path, record.op, record.key, record.anchor, record.position)


def _names(runs: tuple[RunKey, ...]) -> str:
    return " and ".join(run.describe() for run in runs)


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
    return replace(record, removed=False, stale=False, adopted=False, replaced=False) == new


def _replacing(op: Operation) -> Operation:
    """``op``, replacing what it would conflict with, if it can (``InsertInto``, ``SetKey``,
    ``ReplaceRegion``)."""
    if isinstance(op, InsertInto | SetKey | ReplaceRegion):
        return dataclasses.replace(op, replace=True)
    return op
