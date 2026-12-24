"""Importing something in a source file. The edit backend for the file's type applies it."""

import keyword
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from joinwright._paths import validate_path
from joinwright._plan import Operation
from joinwright.errors import PlanError

__all__ = ["AddImport"]

_AS = re.compile(r"\s+as\s+")
_PYTHON = (".py", ".pyi")


@dataclass(frozen=True)
class AddImport(Operation):
    """Add an import to a source file, unless it's already there.

    In Python, without ``names``, adds ``import module``; with them, ``from module import
    names``. Either side can have an alias, written as in Python::

        ops.AddImport("app/main.py", "os")                        # import os
        ops.AddImport("app/main.py", "numpy as np")               # import numpy as np
        ops.AddImport("app/main.py", "app.routes", ["invoices"])  # from app.routes import invoices
        ops.AddImport("app/main.py", ".models", ["User as U"])    # from .models import User as U

    TypeScript files (which need the ``typescript`` extra) work the same way. The module is
    written as in the import, without quotes; ``default`` is the default export's name, and
    ``type`` before a name imports only its type::

        ops.AddImport("src/app.ts", "./users", ["usersRouter"])
        # import { usersRouter } from "./users";
        ops.AddImport("src/app.ts", "express", ["default as express", "type Request"])
        # import express, { type Request } from "express";
        ops.AddImport("src/app.ts", "node:path as path")  # import * as path from "node:path";
        ops.AddImport("src/app.ts", "./polyfills")        # import "./polyfills";

    An import is already there if an import statement at the top level of the file binds the
    same name to the same thing: ``import numpy as np`` doesn't count as ``import numpy``,
    and ``import app.routes`` doesn't count as ``from app.routes import invoices``
    (ADR-0013, and ADR-0026 for TypeScript).

    It's a conflict if the file imports the name from somewhere else or defines it, since the code
    that uses it would change its meaning (ADR-0034).

    Names missing from an existing import of the same module are added to it. Otherwise a
    new statement goes after the imports at the top of the file.

    Args:
        path: The file, relative to the project root.
        module: The module, optionally ``"module as alias"`` when there are no ``names``.
            In Python, relative modules (``".models"``, ``".."``) need ``names``.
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
        module, alias = _split_alias(self.path, self.module, what="module")
        object.__setattr__(self, "module", _join(module, alias))
        if names and alias is not None:
            raise PlanError(
                f"AddImport {self.path!r}: {self.module!r} has an alias, but an alias only"
                " applies to 'import module'; alias the names instead"
            )
        if not names and module.startswith(".") and _is_python(self.path):
            raise PlanError(
                f"AddImport {self.path!r}: relative module {module!r} needs names, as in"
                f" 'from {module} import name'"
            )

    @property
    def module_name(self) -> str:
        """The module without its alias."""
        return _split_alias(self.path, self.module, what="module")[0]

    @property
    def module_alias(self) -> str | None:
        """The alias in ``"module as alias"``, or ``None``."""
        return _split_alias(self.path, self.module, what="module")[1]

    @property
    def aliased_names(self) -> tuple[tuple[str, str | None], ...]:
        """Each of ``names`` as ``(name, alias)``, with ``None`` for no alias."""
        return tuple(_split_alias(self.path, name, what="name") for name in self.names)

    def __str__(self) -> str:
        """The import written as in Python, e.g. ``"from app.routes import invoices"``.

        The manifest records this form for every language. Backends show the import in the
        file's own language (:meth:`EditBackend.describe
        <joinwright.backends.EditBackend>`).
        """
        if self.names:
            return f"from {self.module_name} import {', '.join(self.names)}"
        return f"import {self.module}"


def _is_python(path: str) -> bool:
    return PurePosixPath(path).suffix in _PYTHON


def _join(name: str, alias: str | None) -> str:
    return name if alias is None else f"{name} as {alias}"


def _is_name(text: str) -> bool:
    return text.isidentifier() and not keyword.iskeyword(text)


def _is_module(text: str) -> bool:
    dotted = text.lstrip(".")
    if not dotted:
        return text != ""  # "." and ".." are relative packages
    return all(_is_name(part) for part in dotted.split("."))


def _split_alias(path: str, text: object, *, what: str) -> tuple[str, str | None]:
    """Split ``"name as alias"``, checking both.

    Python's rules are checked here, so a mistake is reported where the op is made. What's
    valid in another language is for its backend to say; here it only has to be text that
    can be recorded and read back.
    """
    if not isinstance(text, str):
        raise PlanError(f"AddImport {path!r}: each {what} must be a str, not {text!r}")
    parts = _AS.split(text.strip())
    name, alias = parts[0], parts[1] if len(parts) == 2 else None
    if not _is_python(path):
        if what == "name":
            name = " ".join(name.split())  # "type  User"
        if len(parts) > 2 or not name or "," in name or (what == "module" and " " in name):
            raise PlanError(f"AddImport {path!r}: invalid {what} {text!r}")
        return name, alias
    valid = (
        len(parts) <= 2
        and (_is_module(name) if what == "module" else _is_name(name))
        and (alias is None or _is_name(alias))
    )
    if not valid:
        example = "'app.models' or 'numpy as np'" if what == "module" else "'User' or 'User as U'"
        raise PlanError(f"AddImport {path!r}: invalid {what} {text!r}; expected e.g. {example}")
    return name, alias
