"""Exceptions raised by joinwright.

Every exception joinwright raises on purpose derives from :class:`JoinwrightError`, so
callers (and the CLI) can catch one type. Messages name the file and the operation involved
and, where possible, say what to do about it.
"""

__all__ = [
    "ConflictError",
    "InvalidPathError",
    "JoinwrightError",
    "PlanError",
    "TemplateError",
    "TemplateNotFoundError",
    "UnsupportedOperationError",
    "WorkspaceError",
    "WriteError",
]


class JoinwrightError(Exception):
    """Base class for all joinwright errors."""


class InvalidPathError(JoinwrightError, ValueError):
    """A path is not a valid project-relative file path, or it escapes the project."""


class PlanError(JoinwrightError):
    """A plan can't be executed as written, e.g. a ``Render`` op without templates."""


class UnsupportedOperationError(PlanError):
    """No handler is available for an operation."""


class TemplateError(JoinwrightError):
    """A template could not be loaded or rendered."""


class TemplateNotFoundError(TemplateError):
    """A template name did not match any template in the plan's templates."""


class ConflictError(JoinwrightError):
    """An operation would overwrite content that joinwright doesn't own.

    For example, ``CreateFile`` on a path that already exists with different content.
    """


class WorkspaceError(JoinwrightError):
    """A project file can't be read or used, e.g. it isn't UTF-8 or is a directory."""


class WriteError(WorkspaceError):
    """Writing changes to disk failed. Files that were not yet replaced are left as they were."""
