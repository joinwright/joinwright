"""Executing plans: apply operations in memory, diff, then write."""

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import get_args

from joinwright._batch import Batch
from joinwright._diff import unified_diff
from joinwright._edits import updates_by_identity
from joinwright._formatting import Formatter
from joinwright._manifest import MANIFEST_PATH, RunKey, dumps
from joinwright._plan import Operation, Plan
from joinwright._records import describe_edit, in_its_language, is_from_package, record_of
from joinwright._regenerate import (
    Kept,
    OnHandEdit,
    Regeneration,
    Skipped,
    misplaced_error,
    stale_warning,
)
from joinwright._setups import Setup
from joinwright._workspace import FileChange, Workspace, normalize_newlines
from joinwright.backends._base import EditBackend, default_registry
from joinwright.backends._order import Blocked, Ordered
from joinwright.errors import (
    BackendError,
    ConflictError,
    JoinwrightError,
    NotApplicableError,
    ParseError,
    PlanError,
    TemplateError,
    UnsupportedOperationError,
)
from joinwright.ops._code import InsertInto
from joinwright.ops._config import SetKey, format_key
from joinwright.ops._files import CreateFile, CreateOnce, Render
from joinwright.ops._region import ReplaceRegion

__all__ = ["Kept", "OnHandEdit", "Result", "Skipped", "apply_in", "execute", "execute_in"]


@dataclass(frozen=True)
class Result:
    """What a plan changed, or would change in a dry run.

    Args:
        changes: The changed files, sorted by path.
        diff: A unified diff of all changes; ``""`` if nothing changed.
        dry_run: Whether this was a dry run (nothing written).
        warnings: Things the caller should know about, e.g. that the generator that ran
            replaces another one with the same name, or that an edited file was left
            unformatted.
        kept: What the run left as changed by hand instead of writing (``--keep``).
        skipped: What the run didn't write because it was removed by hand.
        manifest_updated: Whether ``.joinwright/manifest.toml`` changed (in a dry run:
            would change). It isn't in ``changes`` or ``diff`` (ADR-0017).
        recorded: How many files that already matched the run's output were recorded in
            the manifest (adopted), e.g. on the first run in a project generated before.
    """

    changes: tuple[FileChange, ...]
    diff: str
    dry_run: bool
    warnings: tuple[str, ...] = ()
    kept: tuple[Kept, ...] = field(default=(), kw_only=True)
    skipped: tuple[Skipped, ...] = field(default=(), kw_only=True)
    manifest_updated: bool = field(default=False, kw_only=True)
    recorded: int = field(default=0, kw_only=True)

    @property
    def changed_paths(self) -> tuple[str, ...]:
        """The paths of the changed files, sorted."""
        return tuple(change.path for change in self.changes)

    @property
    def has_changes(self) -> bool:
        """Whether the plan changes anything."""
        return bool(self.changes)


def execute(
    plan: Plan,
    project: str | os.PathLike[str],
    *,
    dry_run: bool,
    formatter: Formatter | None = None,
    generator: str | None = None,
    options: Mapping[str, object] | None = None,
    on_hand_edit: OnHandEdit = "stop",
    restore: bool = False,
) -> Result:
    """Apply ``plan`` to the project directory ``project``.

    All operations are applied in memory first, in order. Operations that edit files go to
    the edit backend for the file's type (see :mod:`joinwright.backends`); every file they
    edit is checked to parse before any operation runs, and again after each one. If any
    operation fails, nothing is written. With ``dry_run=True`` the result is returned
    without writing; otherwise the changed files are written: each to
    a temporary file first, then all are renamed into place.

    Args:
        plan: The plan to apply.
        project: The project's root directory.
        dry_run: If true, compute the changes and diff but write nothing. Required, so a
            caller always says whether files should be written.
        formatter: Applied to each created file's text before it's compared with the file
            on disk, so dry runs show formatted output and re-runs stay idempotent. Files
            changed by edits are formatted after all operations, but only if they were
            formatted before (otherwise the result has a warning), so lines the plan didn't
            touch never change (ADR-0012). The project's configured formatter isn't used:
            :func:`joinwright.run` does that.
        generator: The name to record in ``.joinwright/manifest.toml``. Without it, the
            manifest isn't read or written, and a file that exists with different content
            is always a conflict. :func:`joinwright.run` passes the generator's name.
        options: The options to record with ``generator``, as given (``None`` values left
            out). :func:`joinwright.run` leaves out options at their default.
        on_hand_edit: With ``generator``, what to do with a generated file changed by hand
            since joinwright wrote it: ``"stop"`` the run with
            :class:`~joinwright.errors.HandEditError`, ``"keep"`` the file as it is, or
            ``"overwrite"`` it (also files that conflict). See ADR-0017.
        restore: With ``generator``, write generated files that were deleted by hand
            again, instead of skipping them with a warning.

    Raises:
        HandEditError: if a generated file was changed by hand and ``on_hand_edit`` is
            ``"stop"``. Nothing is written.
        ManifestError: if the manifest can't be read.
        JoinwrightError: or a subclass, if the plan can't be applied. Nothing is written.
    """
    run = RunKey.create(generator, options) if generator is not None else None
    return execute_in(
        Workspace(project),
        plan,
        dry_run=dry_run,
        formatter=formatter,
        setup=Setup(run) if run is not None else None,
        on_hand_edit=on_hand_edit,
        restore=restore,
    )


def execute_in(
    workspace: Workspace,
    plan: Plan,
    *,
    dry_run: bool,
    formatter: Formatter | None = None,
    setup: Setup | None = None,
    on_hand_edit: OnHandEdit = "stop",
    restore: bool = False,
) -> Result:
    """Apply ``plan`` in an existing workspace, as :func:`execute` does.

    Use this when the workspace was already read from, e.g. by a generator's
    :class:`~joinwright.Context`, so the plan sees the same view of the files. ``setup``
    turns the manifest on, like :func:`execute`'s ``generator`` and ``options``, and says
    which earlier runs this one replaces.
    """
    result, regen = apply_in(
        workspace,
        plan,
        dry_run=dry_run,
        formatter=formatter,
        setup=setup,
        on_hand_edit=on_hand_edit,
        restore=restore,
    )
    if regen is not None:
        result = replace(result, warnings=(*result.warnings, *stale_warning(regen.stale)))
    if not dry_run:
        workspace.commit()
    return result


def apply_in(
    workspace: Workspace,
    plan: Plan,
    *,
    dry_run: bool,
    formatter: Formatter | None = None,
    setup: Setup | None = None,
    on_hand_edit: OnHandEdit = "stop",
    restore: bool = False,
    batch: Batch | None = None,
) -> tuple[Result, Regeneration | None]:
    """Apply ``plan`` as :func:`execute_in` does, but only in memory.

    Without ``dry_run``, the workspace has the new manifest too, so more runs can follow before
    everything is written. ``batch`` is what those runs know about each other. What's no longer
    generated isn't in the result's warnings: a later run may still make it.
    """
    if on_hand_edit not in get_args(OnHandEdit):
        raise ValueError(
            f"on_hand_edit must be 'stop', 'keep' or 'overwrite', not {on_hand_edit!r}"
        )
    _check_created_once(workspace, plan)
    regen = None
    if setup is not None:
        regen = Regeneration(
            workspace,
            setup,
            on_hand_edit=on_hand_edit,
            restore=restore,
            registry=default_registry,
            batch=batch,
        )
    before = workspace.snapshot()
    if regen is not None:
        regen.check_plan(plan)
    backends, checkers, types = _backends(workspace, plan)
    _check_set_once(workspace, plan, backends)
    edited: dict[str, EditBackend] = {}
    left_out: list[_LeftOut] = []
    done: dict[str, list[_Done]] = {}
    for op in plan.ops:
        backend = backends.get(id(op))
        if backend is None:
            _apply(op, plan, workspace, formatter, regen)
            continue
        real = workspace.real_path(op.path)
        try:
            todo = op if regen is None else regen.edit(op, backend)
            if todo is not None:
                text = regen.replaced.get(id(op)) if regen is not None else None
                _edit(todo, backend, checkers[real], types.get(real), workspace, text)
                edited[real] = backend
            done.setdefault(real, []).append(_Done(op, backend, workspace.read(real) or ""))
        except NotApplicableError as exc:
            left_out.append(_LeftOut(op, backend, str(exc), len(done.get(real, ()))))
            if regen is not None:
                regen.leave_out(op, backend)
    created = {
        workspace.real_path(op.path) for op in plan.ops if isinstance(op, CreateFile | Render)
    }
    # Those that the plan creates are written again on every run, and edited again.
    edited_files = {real: edits for real, edits in done.items() if real not in created}
    moved, misplaced = _put_in_order(workspace, before, edited_files)
    if regen is not None:
        regen.check(misplaced)
    elif misplaced:
        raise misplaced_error(misplaced)
    for edits in edited_files.values():
        _check_undisturbed(edits, overwritten=on_hand_edit == "overwrite")
    for edit in left_out:
        real = workspace.real_path(edit.op.path)
        _check_left_out(edit, done.get(real, []), workspace.read(real) or "")
    warnings = [*moved, *(edit.warning for edit in left_out)]
    if formatter is not None:
        warnings += _format_edits(workspace, edited, formatter, before)
    changes = tuple(change for change in workspace.changes() if change.path != MANIFEST_PATH)
    result = Result(
        changes=changes, diff=unified_diff(changes), dry_run=dry_run, warnings=tuple(warnings)
    )
    if regen is not None:
        manifest = regen.finish()
        result = replace(
            result,
            warnings=(*regen.warnings, *warnings),
            kept=tuple(regen.kept),
            skipped=tuple(regen.skipped),
            manifest_updated=manifest != regen.old,
            recorded=regen.adopted,
        )
        if result.manifest_updated and not dry_run:
            workspace.write(MANIFEST_PATH, dumps(manifest))
    return result, regen


@dataclass(frozen=True)
class _Done:
    """An edit the plan made, or found or left as it was, and the file's text after it."""

    op: Operation
    backend: EditBackend
    text: str

    def is_in(self, text: str) -> bool:
        try:
            return normalize_newlines(self.backend.apply(text, self.op)) == text
        except JoinwrightError:  # its anchor is gone, or something else has its name
            return False

    def describe(self) -> str:
        return _describe(self.op, self.backend)

    def identity(self) -> tuple[object, ...] | None:
        """What it sets: two edits with the same one set the same thing."""
        identity = getattr(self.backend, "identity", None)
        name = identity(self.op) if callable(identity) else None
        return None if name is None else (type(self.op), getattr(self.op, "anchor", None), name)


def _put_in_order(
    workspace: Workspace, before: Mapping[str, str | None], done: Mapping[str, Sequence[_Done]]
) -> tuple[list[str], list[Blocked]]:
    """Move the definitions that the plan updated to below what they now need (ADR-0034).

    Returns the warnings about it, and the definitions that can't move.
    """
    warnings: list[str] = []
    blocked: list[Blocked] = []
    for change in workspace.changes():
        old, new = before.get(change.path, change.before), change.after
        edits = done.get(change.path, ())
        if old is None or new is None:
            continue
        for backend in dict.fromkeys(edit.backend for edit in edits):
            in_order = getattr(backend, "in_order", None)
            if callable(in_order):
                ops = [edit.op for edit in edits if edit.backend is backend]
                result: Ordered = in_order(old, new, ops)
                workspace.write(change.path, result.text)
                warnings += result.warnings
                blocked += result.blocked
    return warnings, blocked


@dataclass(frozen=True)
class _LeftOut:
    """An edit that didn't suit the project when its turn came (NotApplicableError)."""

    op: Operation
    backend: EditBackend
    warning: str
    position: int  # how many edits of the file came before it


def _describe(op: Operation, backend: EditBackend) -> str:
    """E.g. ``InsertInto (function 'health')``."""
    name = type(op).__name__
    what = None
    if isinstance(op, SetKey):
        what = format_key(op.keys)
    elif isinstance(op, InsertInto):
        what = in_its_language(op, backend)
    if what is None:
        try:
            what = describe_edit(record_of(op, RunKey.create("plan", None)))
        except PlanError:  # an op of a package's own, which can't be recorded
            return name
    return f"{name} ({what})"


def _check_left_out(edit: _LeftOut, edits: Sequence[_Done], text: str) -> None:
    """Check that an edit that was left out still doesn't suit the file after the whole plan.

    If it does, the next run would make it, and give another result (ADR-0028).

    Raises:
        PlanError: naming the operation it should come after.
    """

    def suits(text: str) -> bool:
        try:
            edit.backend.apply(text, edit.op)
        except JoinwrightError:
            return False
        return True

    if not suits(text):
        return
    name = type(edit.op).__name__
    enabling = next((other for other in edits[edit.position :] if suits(other.text)), None)
    after = "a later operation" if enabling is None else enabling.describe()
    raise PlanError(
        f"{edit.op.path!r}: the plan's operations are in the wrong order."
        f" {_describe(edit.op, edit.backend)} can only be done after {after}, so this run would"
        " leave it out and the next one wouldn't.",
        hint=f"In the generator, put {name} after"
        f" {'that operation' if enabling is None else type(enabling.op).__name__}.",
    )


def _check_set_once(workspace: Workspace, plan: Plan, backends: Mapping[int, EditBackend]) -> None:
    """Check that no two operations from packages set the same thing, before any op runs.

    Their backend may add a second one, and the next run couldn't tell which to update (ADR-0038).

    Raises:
        PlanError: naming what's set twice.
    """
    first: dict[tuple[object, ...], Operation] = {}
    for op in plan.ops:
        backend = backends.get(id(op))
        if backend is None or not is_from_package(op) or not updates_by_identity(backend):
            continue
        name = backend.identity(op)  # type: ignore[attr-defined]
        if name is None:
            continue
        other = first.setdefault((workspace.real_path(op.path), type(op), name), op)
        if other != op:
            raise _set_twice(_Done(op, backend, ""))


def _set_twice(edit: _Done) -> PlanError:
    name = type(edit.op).__name__
    what = edit.describe().removeprefix(f"{name} (").removesuffix(")")
    if is_from_package(edit.op):
        what = in_its_language(edit.op, edit.backend) or what
    return PlanError(
        f"{edit.op.path!r}: the plan has {name} for {what} twice, so the first has no effect.",
        hint="In the generator, keep only the last one.",
    )


def _check_undisturbed(edits: Sequence[_Done], *, overwritten: bool) -> None:
    """Check that the plan left each of its edits of a file as it made it.

    If a later one changed it, the next run wouldn't find it, and would take that for a change
    made by hand (ADR-0028). If it set the same thing again, the first has no effect.

    Args:
        edits: The edits of one file, in order.
        overwritten: Whether changes made by hand were overwritten, which can also be why an
            edit isn't in place.

    Raises:
        PlanError: naming both.
    """
    for index, edit in enumerate(edits[:-1]):
        if edits[-1].text == edit.text or edit.is_in(edits[-1].text) or not edit.is_in(edit.text):
            continue
        later = next(other for other in edits[index + 1 :] if not edit.is_in(other.text))
        path, name = edit.op.path, type(edit.op).__name__
        identity = edit.identity()
        if identity is not None and identity == later.identity():
            raise _set_twice(edit)
        if isinstance(edit.op, InsertInto | SetKey | ReplaceRegion):
            fix = f"make it one operation: give {name} the finished code or value."
        else:
            fix = f"put {name} after {type(later.op).__name__}."
        hint = f"In the generator, {fix}"
        if overwritten:
            hint = (
                f"If code or markers in {path} were moved by hand, put them back and run again."
                f" Otherwise, in the generator, {fix}"
            )
        raise PlanError(
            f"{path!r}: the plan changes its own edit. {later.describe()} changes what"
            f" {edit.describe()} put there, and the next run would take that for a change made"
            " by hand.",
            hint=hint,
        )


def _check_created_once(workspace: Workspace, plan: Plan) -> None:
    """Check no other operation creates a ``CreateOnce``'s file, before any op runs.

    Which of the two applies would depend on whether the file is there already.
    """
    creating = [op for op in plan.ops if isinstance(op, CreateFile | CreateOnce | Render)]
    if not any(isinstance(op, CreateOnce) for op in creating):
        return
    first: dict[str, Operation] = {}
    for op in creating:
        other = first.setdefault(workspace.real_path(op.path), op)
        if other != op and (isinstance(op, CreateOnce) or isinstance(other, CreateOnce)):
            raise PlanError(
                f"{type(op).__name__} {op.path!r}: the plan already creates the file, with"
                f" {type(other).__name__}; a file in CreateOnce can't be created by another"
                " operation as well"
            )


def _backends(
    workspace: Workspace, plan: Plan
) -> tuple[dict[int, EditBackend], dict[str, list[EditBackend]], dict[str, EditBackend]]:
    """Find the backend for each edit in ``plan`` and check the files they edit parse.

    Returns the backend for each edit operation, keyed by ``id(op)``; the backends of each
    edited file's edits, which check it parses before and after every edit; and, for a
    file only a backend for every file edits (a region), its type's backend, which checks
    an edit doesn't break a file that parsed (ADR-0021). Runs before any operation, so an
    unsupported operation or a file with a syntax error fails the plan before anything is
    applied.
    """
    edits = [op for op in plan.ops if not isinstance(op, CreateFile | CreateOnce | Render)]
    if not edits:
        return {}, {}, {}  # don't load backends (and libcst) for plans that only create files
    registry = default_registry()
    backends: dict[int, EditBackend] = {}
    checkers: dict[str, list[EditBackend]] = {}
    types: dict[str, EditBackend] = {}
    for op in edits:
        if not isinstance(getattr(op, "path", None), str):
            raise UnsupportedOperationError(
                f"{type(op).__name__} has no path; operations need a 'path' attribute"
            )
        backend = backends[id(op)] = registry.backend_for(op)
        real = workspace.real_path(op.path)
        known = checkers.setdefault(real, [])
        if backend in known:
            continue
        known.append(backend)
        own = registry.backends_for(op.path)[:1]  # the file type's, or one for every file
        if own and own[0] is not backend:
            types[real] = own[0]
        source = workspace.read(real)
        if source is not None:
            backend.validate(source, op.path)
    for real, known in checkers.items():
        if types.get(real) in known:
            del types[real]  # it edits the file too, so it checks it strictly
    return backends, checkers, types


def _edit(
    op: Operation,
    backend: EditBackend,
    checkers: list[EditBackend],
    own: EditBackend | None,
    workspace: Workspace,
    replaced: str | None = None,
) -> None:
    """Apply ``op``. ``replaced`` is the result, if it takes the place of an old version."""
    op_name = type(op).__name__
    source = workspace.read(op.path)
    if source is None:
        raise PlanError(
            f"{op_name} {op.path!r}: the file doesn't exist, so it can't be edited",
            hint=f"Check the path, or create {op.path} first.",
        )
    text = normalize_newlines(backend.apply(source, op) if replaced is None else replaced)
    if text == source:
        return
    others = [other for other in checkers if other is not backend]
    if own is not None and _parses(own, source, op.path):  # don't make it worse
        others.append(own)
    for checker in [backend, *others]:
        try:
            checker.validate(text, op.path)
        except ParseError as exc:
            if checker is backend:
                raise ParseError(
                    f"{op_name} {op.path!r}: the edited file doesn't parse; this is a bug in"
                    f" the {backend.name} edit backend. {exc}"
                ) from exc
            raise ParseError(  # the op's content, e.g. a region's, broke the file
                f"{op_name} {op.path!r}: the edited file doesn't parse as a {checker.name}"
                f" file. {exc}",
                hint=f"Check the content the generator gives {op_name}.",
            ) from exc
    workspace.write(op.path, text)


def _parses(backend: EditBackend, source: str, path: str) -> bool:
    """Whether ``source`` parses as ``backend``'s file type; not if it can't be loaded
    (``.yml`` without the yaml extra) or the file is a template (Helm, cookiecutter)."""
    try:
        backend.validate(source, path)
    except (ParseError, BackendError):
        return False
    return True


def _format_edits(
    workspace: Workspace,
    edited: dict[str, EditBackend],
    formatter: Formatter,
    texts: Mapping[str, str | None],
) -> list[str]:
    """Format the files edits changed, if that changes no line the plan didn't touch.

    A file that existed is formatted only if it was already formatted, i.e. formatting the
    original changes nothing. Otherwise it's left as the edits made it, with a warning.
    ``texts`` are the files before this plan, which earlier runs may have changed in memory.
    """
    warnings = []
    for change in workspace.changes():
        if change.path not in edited or change.after is None:
            continue
        before = texts.get(change.path, change.before)
        if before is None or normalize_newlines(formatter(change.path, before)) == before:
            workspace.write(change.path, formatter(change.path, change.after))
        else:
            warnings.append(
                f"left the changes to {change.path} unformatted: it isn't formatted the way"
                " [tool.joinwright.format] says, so formatting it would also change lines"
                " the plan didn't touch."
            )
    return warnings


def _apply(
    op: Operation,
    plan: Plan,
    workspace: Workspace,
    formatter: Formatter | None,
    regen: Regeneration | None,
) -> None:
    match op:
        case CreateFile(path=path, content=content):
            _create_file(workspace, "CreateFile", path, content, formatter, regen)
        case Render(template=template, path=path, context=context):
            if plan.templates is None:
                raise PlanError(
                    f"Render {path!r} uses template {template!r}, but the plan has no"
                    " templates; pass Plan(..., templates=Templates.from_directory(...))"
                )
            try:
                content = plan.templates.render(template, context)
            except TemplateError as exc:
                raise type(exc)(f"Render {path!r}: {exc}") from exc
            _create_file(workspace, "Render", path, content, formatter, regen)
        case CreateOnce(op=wrapped):
            if workspace.real_path(wrapped.path) == MANIFEST_PATH:
                raise PlanError(
                    f"CreateOnce {wrapped.path!r}: joinwright writes {MANIFEST_PATH} itself"
                )
            create = not workspace.has_file(wrapped.path)
            if regen is not None:
                create = regen.create_once(wrapped.path, exists=not create)
            if create:
                _apply(wrapped, plan, workspace, formatter, None)  # not recorded
        case _:  # pragma: no cover - other operations go to edit backends (_backends)
            raise AssertionError(f"not a file operation: {op!r}")


def _create_file(
    workspace: Workspace,
    op_name: str,
    path: str,
    content: str,
    formatter: Formatter | None,
    regen: Regeneration | None,
) -> None:
    if formatter is not None:
        content = formatter(path, normalize_newlines(content))
    if regen is not None:
        regen.create(op_name, path, normalize_newlines(content))
        return
    existing = workspace.read(path)
    if existing is None:
        workspace.write(path, content)
    elif existing != normalize_newlines(content):
        real = workspace.real_path(path)
        alias = f" ({path!r} is a link to {real!r})" if real != path else ""
        raise ConflictError(
            f"{op_name} {path!r}: the file already exists with different content{alias}, and"
            " joinwright won't overwrite it.",
            hint=f"Move or delete {path} and run again.",
        )
