"""Operations that create whole files."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from joinwright._paths import validate_path
from joinwright._plan import Operation
from joinwright.errors import PlanError

__all__ = ["CreateFile", "CreateOnce", "Render"]


@dataclass(frozen=True)
class CreateFile(Operation):
    """Create a file with the given text content.

    If the file already exists with the same content (ignoring line-ending style), this is a
    no-op. If it exists with different content, the plan fails with
    :class:`~joinwright.errors.ConflictError`.

    Args:
        path: The file to create, relative to the project root, with forward slashes.
        content: The text to write. Line endings are written as ``\\n``.
    """

    path: str
    content: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", validate_path(self.path))
        if not isinstance(self.content, str):
            raise PlanError(
                f"CreateFile {self.path!r}: content must be a str, "
                f"not {type(self.content).__name__}"
            )


@dataclass(frozen=True, init=False)
class Render(Operation):
    """Create a file by rendering a template from the plan's templates.

    Behaves like :class:`CreateFile` with the rendered text as content.

    Example::

        ops.Render("router.py.j2", "app/routes/invoices.py", name="invoices")

    Args:
        template: The template name, e.g. ``"router.py.j2"``.
        path: The file to create, relative to the project root, with forward slashes.
        **context: Variables available to the template.
    """

    template: str
    path: str
    context: Mapping[str, object] = field(hash=False)

    def __init__(self, template: str, path: str, /, **context: object) -> None:
        if not isinstance(template, str) or not template:
            raise PlanError(f"Render: template must be a non-empty str, not {template!r}")
        object.__setattr__(self, "template", template)
        object.__setattr__(self, "path", validate_path(path))
        object.__setattr__(self, "context", MappingProxyType(dict(context)))


@dataclass(frozen=True)
class CreateOnce(Operation):
    """Create a file that's only a starting point, if it isn't there yet.

    For files people are meant to edit, such as a decision record. If the file exists, it's
    left alone, whatever is in it. It isn't recorded in the manifest, so a hand edit never
    stops a run, ``joinwright status`` doesn't list it, and a file that was deleted is created
    again by the next run, unless a run has it recorded (ADR-0024).

    Example::

        ops.CreateOnce(ops.Render("adr.md.j2", "docs/decisions/0002-caching.md", title="Caching"))

    Args:
        op: The :class:`CreateFile` or :class:`Render` that creates the file. No other
            operation in the plan may create the same file.
    """

    op: CreateFile | Render
    path: str = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.op, CreateFile | Render):
            raise PlanError(
                f"CreateOnce: expected a CreateFile or Render, not {type(self.op).__name__}"
            )
        object.__setattr__(self, "path", self.op.path)
