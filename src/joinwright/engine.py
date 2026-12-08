"""Executing plans: apply operations in memory, diff, then write."""

import os
from dataclasses import dataclass

from joinwright.diff import unified_diff
from joinwright.errors import ConflictError, PlanError, TemplateError, UnsupportedOperationError
from joinwright.formatting import Formatter
from joinwright.ops.files import CreateFile, Render
from joinwright.plan import Operation, Plan
from joinwright.workspace import FileChange, Workspace, normalize_newlines

__all__ = ["Result", "execute", "execute_in"]


@dataclass(frozen=True)
class Result:
    """What a plan changed, or would change in a dry run.

    Args:
        changes: The changed files, sorted by path.
        diff: A unified diff of all changes; ``""`` if nothing changed.
        dry_run: Whether this was a dry run (nothing written).
        warnings: Things the caller should know about, e.g. that the generator that ran
            replaces another one with the same name. Empty for :func:`execute`.
    """

    changes: tuple[FileChange, ...]
    diff: str
    dry_run: bool
    warnings: tuple[str, ...] = ()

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
) -> Result:
    """Apply ``plan`` to the project directory ``project``.

    All operations are applied in memory first, in order. If any of them fails, nothing is
    written. With ``dry_run=True`` the result is returned without writing; otherwise the
    changed files are written (see :meth:`joinwright.workspace.Workspace.commit`).

    Args:
        plan: The plan to apply.
        project: The project's root directory.
        dry_run: If true, compute the changes and diff but write nothing. Required, so a
            caller always says whether files should be written.
        formatter: Applied to each file's new text before it's compared with the file on
            disk, so dry runs show formatted output and re-runs stay idempotent. See
            :func:`joinwright.formatting.load_formatter` for the project's configured one.

    Raises:
        JoinwrightError: or a subclass, if the plan can't be applied. Nothing is written.
    """
    return execute_in(Workspace(project), plan, dry_run=dry_run, formatter=formatter)


def execute_in(
    workspace: Workspace, plan: Plan, *, dry_run: bool, formatter: Formatter | None = None
) -> Result:
    """Apply ``plan`` in an existing workspace, as :func:`execute` does.

    Use this when the workspace was already read from, e.g. by a generator's
    :class:`~joinwright.Context`, so the plan sees the same view of the files.
    """
    for op in plan.ops:
        _apply(op, plan, workspace, formatter)
    changes = tuple(workspace.changes())
    result = Result(changes=changes, diff=unified_diff(changes), dry_run=dry_run)
    if not dry_run:
        workspace.commit()
    return result


def _apply(op: Operation, plan: Plan, workspace: Workspace, formatter: Formatter | None) -> None:
    match op:
        case CreateFile(path=path, content=content):
            _create_file(workspace, "CreateFile", path, content, formatter)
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
            _create_file(workspace, "Render", path, content, formatter)
        case _:
            raise UnsupportedOperationError(
                f"no handler for operation {type(op).__name__}"
                f" on {getattr(op, 'path', '<no path>')!r}"
            )


def _create_file(
    workspace: Workspace, op_name: str, path: str, content: str, formatter: Formatter | None
) -> None:
    if formatter is not None:
        content = formatter(path, normalize_newlines(content))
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
