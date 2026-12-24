"""Exceptions raised by joinwright.

Every exception joinwright raises on purpose derives from :class:`JoinwrightError`, so
callers (and the CLI) can catch one type. Messages name the file and the operation involved
and, where possible, say what to do about it.
"""

__all__ = [
    "AmbiguousAnchorError",
    "AnchorError",
    "AnchorNotFoundError",
    "BackendError",
    "ConflictError",
    "FormatError",
    "GeneratorDefinitionError",
    "GeneratorError",
    "GeneratorFailedError",
    "GeneratorLoadError",
    "GeneratorNotFoundError",
    "HandEditError",
    "InvalidPathError",
    "JoinwrightError",
    "ManifestError",
    "NotApplicableError",
    "OptionsError",
    "ParseError",
    "PlanError",
    "TemplateError",
    "TemplateNotFoundError",
    "UnsupportedOperationError",
    "WorkspaceError",
    "WriteError",
]


class JoinwrightError(Exception):
    """Base class for all joinwright errors.

    Args:
        message: What went wrong. ``str(error)`` is the message.
        hint: An optional short next step for someone using the CLI, e.g. "Move or delete
            LICENSE and run again." It names only actions a CLI user can take, and the CLI
            prints it on its own line after the message.
    """

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.hint = hint
        """A short next step for CLI users, or ``None``."""


class InvalidPathError(JoinwrightError, ValueError):
    """A path is not a valid project-relative file path, or it escapes the project."""


class PlanError(JoinwrightError):
    """A plan can't be executed as written, e.g. a ``Render`` op without templates."""


class UnsupportedOperationError(PlanError):
    """No handler is available for an operation."""


class BackendError(JoinwrightError):
    """An edit backend from the ``joinwright.backends`` entry point group can't be used.

    For example, its package fails to import, or the object it names isn't a backend.
    """


class ParseError(JoinwrightError):
    """A file a plan edits can't be parsed, e.g. a Python file with a syntax error.

    Raised before any operation runs if the file is invalid on disk. If an operation's
    output doesn't parse, that's a bug in the edit backend, and the message says so.
    """


class AnchorError(JoinwrightError):
    """An anchor doesn't identify a place an operation can use.

    For example, the variable ``AppendToList`` names isn't assigned a list.
    """


class AnchorNotFoundError(AnchorError):
    """Nothing in the file matches an anchor. The message suggests close matches."""


class AmbiguousAnchorError(AnchorError):
    """More than one place in the file matches an anchor; joinwright won't pick one."""


class TemplateError(JoinwrightError):
    """A template could not be loaded or rendered."""


class TemplateNotFoundError(TemplateError):
    """A template name did not match any template in the plan's templates."""


class ConflictError(JoinwrightError):
    """An operation would overwrite content that joinwright doesn't own.

    For example, ``CreateFile`` on a path that already exists with different content.
    """


class NotApplicableError(JoinwrightError):
    """An edit doesn't suit this project's file, though nothing is wrong with either.

    An edit backend raises it, e.g. for ``AddDependency`` when ``pyproject.toml`` has no
    ``[project]`` table. The engine leaves the edit out, adds the message to
    :attr:`Result.warnings <joinwright.Result.warnings>`, and carries on with the plan. The
    message says what wasn't done, why, and what the user may have to do.
    """


class HandEditError(ConflictError):
    """A run would overwrite a file changed by hand since joinwright wrote it (ADR-0017).

    Raised once for the whole run, listing every hand edit and conflict in it. Run with
    ``on_hand_edit="overwrite"`` (``--overwrite``) or ``"keep"`` (``--keep``) to go on.

    Args:
        paths: The files changed by hand.
        conflicts: The files that conflict for other reasons (ADR-0017's F3 and F5).
    """

    def __init__(
        self,
        message: str,
        *,
        paths: tuple[str, ...],
        conflicts: tuple[str, ...] = (),
        hint: str | None = None,
    ) -> None:
        super().__init__(message, hint=hint)
        self.paths = paths
        """The files changed by hand."""
        self.conflicts = conflicts
        """The files that conflict for other reasons."""


class ManifestError(JoinwrightError):
    """``.joinwright/manifest.toml`` can't be used: invalid, or from a newer joinwright.

    joinwright never overwrites a manifest it can't read.
    """


class WorkspaceError(JoinwrightError):
    """A project file can't be read or used, e.g. it isn't UTF-8 or is a directory."""


class WriteError(WorkspaceError):
    """Writing changes to disk failed. Files that were not yet replaced are left as they were.

    Also raised, with nothing written, if a file changed on disk since it was read.
    """


class FormatError(JoinwrightError):
    """A formatter configured in ``[tool.joinwright.format]`` failed or is misconfigured."""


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

    def __init__(
        self,
        message: str,
        *,
        generator: str,
        location: str | None = None,
        hint: str | None = None,
    ) -> None:
        super().__init__(message, hint=hint)
        self.generator = generator
        """The name of the generator that failed."""
        self.location = location
        """Where in the generator's own code it failed, e.g.
        ``".joinwright/generators/docs.py, line 12, in changelog"``, or ``None``."""


class OptionsError(JoinwrightError, ValueError):
    """Options given to a generator are invalid: unknown, missing, or of the wrong type."""
