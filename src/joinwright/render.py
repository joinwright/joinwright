"""Rendering Jinja2 templates for ``Render`` operations."""

import difflib
import os
from collections.abc import Mapping
from pathlib import Path

import jinja2

from joinwright._exceptions import describe_exception
from joinwright.errors import TemplateError, TemplateNotFoundError

__all__ = ["Templates"]

_MAX_LISTED = 10


def _environment(loader: jinja2.BaseLoader) -> jinja2.Environment:
    return jinja2.Environment(
        loader=loader,
        # A missing variable is a bug in the generator, never an empty string.
        undefined=jinja2.StrictUndefined,
        # Generated files should end with a newline when the template does.
        keep_trailing_newline=True,
        # Block tags on their own line don't leave blank lines or indentation behind.
        trim_blocks=True,
        lstrip_blocks=True,
        # Templates produce source code, not HTML.
        autoescape=False,
    )


class Templates:
    """A set of Jinja2 templates that ``Render`` operations can use by name.

    Create one with :meth:`from_directory` or :meth:`from_package`, and attach it to a
    :class:`~joinwright.Plan`. Templates are rendered with ``StrictUndefined`` (an undefined
    variable is an error), ``keep_trailing_newline``, ``trim_blocks`` and ``lstrip_blocks``,
    and without HTML autoescaping.
    """

    def __init__(self, loader: jinja2.BaseLoader, *, description: str) -> None:
        """Wrap a Jinja2 loader. Prefer :meth:`from_directory` or :meth:`from_package`.

        Args:
            loader: Where templates are loaded from.
            description: Where the templates live, for error messages.
        """
        self.description = description
        self._env = _environment(loader)

    def __repr__(self) -> str:
        return f"Templates({self.description})"

    @classmethod
    def from_directory(cls, path: str | os.PathLike[str]) -> "Templates":
        """Load templates from a directory.

        Raises:
            TemplateError: if the directory doesn't exist.
        """
        directory = Path(path)
        if not directory.is_dir():
            raise TemplateError(f"template directory {str(directory)!r} does not exist")
        return cls(jinja2.FileSystemLoader(directory), description=f"directory {str(directory)!r}")

    @classmethod
    def from_package(cls, package: str, path: str = "templates") -> "Templates":
        """Load templates from a directory inside an importable package.

        Args:
            package: The package name, e.g. ``"my_generators"``.
            path: The directory inside the package. Defaults to ``"templates"``.

        Raises:
            TemplateError: if the package can't be imported or has no such directory.
        """
        try:
            loader = jinja2.PackageLoader(package, path)
        except (ImportError, ValueError) as exc:
            raise TemplateError(
                f"can't load templates from package {package!r}, directory {path!r}: {exc}"
            ) from exc
        return cls(loader, description=f"package {package!r}, directory {path!r}")

    def names(self) -> list[str]:
        """Return the names of all available templates, sorted."""
        return sorted(self._env.list_templates())

    def render(self, name: str, context: Mapping[str, object]) -> str:
        """Render template ``name`` with ``context``.

        Raises:
            TemplateNotFoundError: if there is no template called ``name`` (or one it
                includes).
            TemplateError: if the template has a syntax error, uses an undefined variable, or
                fails in another way.
        """
        try:
            return self._env.get_template(name).render(context)
        except jinja2.TemplateNotFound as exc:
            missing = exc.name if isinstance(exc.name, str) else name
            raise TemplateNotFoundError(self._not_found_message(missing)) from exc
        except jinja2.TemplateSyntaxError as exc:
            raise TemplateError(
                f"syntax error in template {exc.name or name!r}, line {exc.lineno}: {exc.message}"
            ) from exc
        except jinja2.UndefinedError as exc:
            provided = ", ".join(sorted(context)) or "(nothing)"
            raise TemplateError(
                f"template {name!r}: {exc.message}. Variables provided: {provided}"
            ) from exc
        except (Exception, SystemExit) as exc:  # an expression in it, or a value's own code
            raise TemplateError(f"template {name!r} failed: {describe_exception(exc)}") from exc

    def _not_found_message(self, name: str) -> str:
        message = f"template {name!r} not found in {self.description}."
        names = self.names()
        if not names:
            return f"{message} It contains no templates."
        close = difflib.get_close_matches(name, names, n=1)
        if close:
            message += f" Did you mean {close[0]!r}?"
        listed = ", ".join(names[:_MAX_LISTED])
        if len(names) > _MAX_LISTED:
            listed += f", ... ({len(names) - _MAX_LISTED} more)"
        return f"{message} Available: {listed}."
