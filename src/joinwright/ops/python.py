"""Operations that edit Python files. The Python edit backend applies them (libcst)."""

import keyword
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from joinwright._paths import validate_path
from joinwright.errors import PlanError
from joinwright.plan import Operation

__all__ = ["AddImport"]

_AS = re.compile(r"\s+as\s+")


@dataclass(frozen=True)
class AddImport(Operation):
    """Add an import to a Python file, unless it's already there.

    Without ``names``, adds ``import module``; with them, ``from module import names``.
    Either side can have an alias, written as in Python::

        ops.AddImport("app/main.py", "os")                        # import os
        ops.AddImport("app/main.py", "numpy as np")               # import numpy as np
        ops.AddImport("app/main.py", "app.routes", ["invoices"])  # from app.routes import invoices
        ops.AddImport("app/main.py", ".models", ["User as U"])    # from .models import User as U

    An import is already there if a module-level import statement binds the same name to
    the same thing: ``import numpy as np`` doesn't count as ``import numpy``, and
    ``import app.routes`` doesn't count as ``from app.routes import invoices`` (ADR-0013).

    Names missing from an existing module-level ``from module import ...`` are added to it.
    Otherwise a new statement goes after the imports at the top of the file.

    Args:
        path: The Python file, relative to the project root.
        module: The module, optionally ``"module as alias"`` when there are no ``names``.
            Relative modules (``".models"``, ``".."``) need ``names``.
        names: Names to import from ``module``, each optionally ``"name as alias"``.
            Stored as a tuple, without duplicates.
    """

    path: str
    module: str
    names: Sequence[str] = field(default=())

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", validate_path(self.path))
        if isinstance(self.names, str):
            raise PlanError(
                f"AddImport {self.path!r}: names must be a list of names, not a str;"
                f" write [{self.names!r}]"
            )
        names = tuple(
            dict.fromkeys(_join(*_split_alias(self.path, name, what="name")) for name in self.names)
        )
        object.__setattr__(self, "names", names)
        module, alias = _split_alias(self.path, self.module, what="module", dotted=True)
        object.__setattr__(self, "module", _join(module, alias))
        if names and alias is not None:
            raise PlanError(
                f"AddImport {self.path!r}: {self.module!r} has an alias, but an alias only"
                " applies to 'import module'; alias the names instead"
            )
        if not names and module.startswith("."):
            raise PlanError(
                f"AddImport {self.path!r}: relative module {module!r} needs names, as in"
                f" 'from {module} import name'"
            )

    @property
    def module_name(self) -> str:
        """The module without its alias."""
        return _split_alias(self.path, self.module, what="module", dotted=True)[0]

    @property
    def module_alias(self) -> str | None:
        """The alias in ``"module as alias"``, or ``None``."""
        return _split_alias(self.path, self.module, what="module", dotted=True)[1]

    @property
    def aliased_names(self) -> tuple[tuple[str, str | None], ...]:
        """Each of ``names`` as ``(name, alias)``, with ``None`` for no alias."""
        return tuple(_split_alias(self.path, name, what="name") for name in self.names)

    def __str__(self) -> str:
        """The import as Python source, e.g. ``"from app.routes import invoices"``."""
        if self.names:
            return f"from {self.module_name} import {', '.join(self.names)}"
        return f"import {self.module}"


def _join(name: str, alias: str | None) -> str:
    return name if alias is None else f"{name} as {alias}"


def _is_name(text: str) -> bool:
    return text.isidentifier() and not keyword.iskeyword(text)


def _is_module(text: str) -> bool:
    dotted = text.lstrip(".")
    if not dotted:
        return text != ""  # "." and ".." are relative packages
    return all(_is_name(part) for part in dotted.split("."))


def _split_alias(
    path: str, text: object, *, what: str, dotted: bool = False
) -> tuple[str, str | None]:
    if not isinstance(text, str):
        raise PlanError(f"AddImport {path!r}: each {what} must be a str, not {text!r}")
    parts = _AS.split(text.strip())
    name, alias = parts[0], parts[1] if len(parts) == 2 else None
    valid = (
        len(parts) <= 2
        and (_is_module(name) if dotted else _is_name(name))
        and (alias is None or _is_name(alias))
    )
    if not valid:
        example = "'app.models' or 'numpy as np'" if dotted else "'User' or 'User as U'"
        raise PlanError(f"AddImport {path!r}: invalid {what} {text!r}; expected e.g. {example}")
    return name, alias
