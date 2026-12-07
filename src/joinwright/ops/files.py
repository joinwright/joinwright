"""Operations that create whole files."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from joinwright._paths import validate_path
from joinwright.errors import PlanError
from joinwright.plan import Operation

__all__ = ["CreateFile", "Render"]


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
