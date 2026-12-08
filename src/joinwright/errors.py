"""Exceptions raised by joinwright.

Every exception joinwright raises on purpose derives from :class:`JoinwrightError`, so
callers (and the CLI) can catch one type. Messages name the file and the operation involved
and, where possible, say what to do about it.
"""

__all__ = [
    "ConflictError",
    "GeneratorDefinitionError",
    "GeneratorError",
    "GeneratorFailedError",
    "GeneratorLoadError",
    "GeneratorNotFoundError",
    "InvalidPathError",
    "JoinwrightError",
    "OptionsError",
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


class GeneratorError(JoinwrightError):
    """Base class for errors about finding, defining or running a generator."""


class GeneratorDefinitionError(GeneratorError):
    """A generator is defined incorrectly, e.g. an invalid name or unsupported option type.

    Raised when the ``@generator`` decorator runs, so the generator's author sees it.
    """


class GeneratorNotFoundError(GeneratorError):
    """No generator has the requested name."""


class GeneratorLoadError(GeneratorError):
    """The requested generator exists but couldn't be loaded, e.g. its package fails to import."""


class GeneratorFailedError(GeneratorError):
    """A generator's own code raised an unexpected exception (available as ``__cause__``)."""

    def __init__(self, message: str, *, generator: str) -> None:
        super().__init__(message)
        self.generator = generator
        """The name of the generator that failed."""


class OptionsError(JoinwrightError, ValueError):
    """Options given to a generator are invalid: unknown, missing, or of the wrong type."""
