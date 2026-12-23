"""Defining generators: the ``@generator`` decorator, ``Generator`` objects and ``Context``.

See ADR-0006. A generator is a function ``(opts, ctx) -> Plan`` that ``@generator`` turns
into a named :class:`Generator`. There is no global registry; discovery
(:mod:`joinwright.discovery`) collects ``Generator`` objects from built-ins, installed
packages and project-local files.
"""

import inspect
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, overload

from joinwright._paths import validate_path
from joinwright.errors import GeneratorDefinitionError, PlanError
from joinwright.ops.files import CreateOnce, Render
from joinwright.options import option_specs
from joinwright.plan import Operation, Plan
from joinwright.render import Templates
from joinwright.workspace import Workspace

__all__ = ["Context", "Generator", "NoOptions", "generator"]

_NAME = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
TEMPLATES_DIR = "templates"


@dataclass(frozen=True)
class NoOptions:
    """The options of a generator that declares none."""


class Context:
    """Read-only access to the project for a running generator.

    Reads go through the same workspace the engine then applies the plan in, so paths
    follow the same rules (project-relative, forward slashes, symlinks resolved and kept
    inside the project) and line endings read as ``\\n``.
    """

    def __init__(self, workspace: Workspace, generator: str) -> None:
        self._workspace = workspace
        self._generator = generator

    @property
    def project(self) -> Path:
        """The resolved project root."""
        return self._workspace.root

    @property
    def generator(self) -> str:
        """The name of the generator being run."""
        return self._generator

    def read(self, path: str) -> str | None:
        """Return the text of ``path``, or ``None`` if it doesn't exist."""
        return self._workspace.read(path)

    def exists(self, path: str) -> bool:
        """Return whether ``path`` exists."""
        return self._workspace.exists(path)

    def glob(self, pattern: str) -> list[str]:
        """Return the project files matching ``pattern`` (e.g. ``"app/**/*.py"``), sorted.

        Paths are project-relative with forward slashes. Directories, and files whose real
        path is outside the project, are left out.

        Raises:
            InvalidPathError: if the pattern is absolute or escapes the project.
        """
        root = self.project
        matches: list[str] = []
        for path in root.glob(validate_path(pattern)):
            if path.is_file() and path.resolve().is_relative_to(root):
                matches.append(path.relative_to(root).as_posix())
        return sorted(matches)


type GeneratorFunction[Opts] = Callable[[Opts, Context], Plan | Sequence[Operation]]


@dataclass(frozen=True, eq=False)
class Generator[Opts]:
    """A named generator, created by :func:`generator`.

    Calling it calls the function and returns its plan, with the generator's templates
    filled in (see :meth:`__call__`), so a generator can be tested by calling it directly.
    """

    name: str
    """The generator's name, lowercase kebab-case."""
    function: GeneratorFunction[Opts] = field(repr=False)
    """The decorated function."""
    options: type[Opts]
    """The options dataclass (:class:`NoOptions` if none was given)."""
    description: str = ""
    """A one-line description, shown by ``joinwright list`` and ``show``."""
    templates: Templates | None = None
    """Explicit templates, overriding the default ``templates/`` directory."""

    @property
    def module_file(self) -> Path | None:
        """The file the generator's function is defined in, if it has one."""
        module = sys.modules.get(self.function.__module__)
        filename = getattr(module, "__file__", None)
        return Path(filename) if filename else None

    @property
    def default_templates_dir(self) -> Path | None:
        """The ``templates/`` directory next to :attr:`module_file` (it may not exist)."""
        module_file = self.module_file
        return module_file.parent / TEMPLATES_DIR if module_file else None

    def __call__(self, opts: Opts, ctx: Context) -> Plan:
        """Run the generator's function and return its plan.

        A returned list of operations is wrapped in a :class:`~joinwright.Plan`. If the plan
        has no templates, it gets :attr:`templates`, or else the default ``templates/``
        directory if it exists.

        Raises:
            PlanError: if the function doesn't return a plan or a list of operations, or the
                plan uses ``Render`` and no templates are available.
        """
        result = self.function(opts, ctx)
        if isinstance(result, Plan):
            plan = result
        elif isinstance(result, list | tuple):
            plan = Plan(result)
        else:
            hint = None
            if result is None:
                hint = "Is there a return missing at the end of its function?"
            elif inspect.isgenerator(result) or inspect.isasyncgen(result):
                hint = "Return a list of the operations instead of using yield."
            elif inspect.iscoroutine(result):
                result.close()  # or Python warns that it was never awaited
                hint = "Its function can't be async: write def instead of async def."
            elif isinstance(result, Operation):
                hint = "Put the operation in a list: return [ops.CreateFile(...)]."
            raise PlanError(
                f"generator {self.name!r} returned {type(result).__name__};"
                " expected a Plan or a list of operations",
                hint=hint,
            )
        if plan.templates is not None:
            return plan
        templates = self.templates or self._default_templates()
        if templates is not None:
            return replace(plan, templates=templates)
        ops = (op.op if isinstance(op, CreateOnce) else op for op in plan.ops)
        if any(isinstance(op, Render) for op in ops):
            where = self.default_templates_dir
            create = f"create {str(where)!r}" if where else "add a templates/ directory"
            raise PlanError(
                f"generator {self.name!r} uses Render but has no templates: {create},"
                " or pass templates= to @generator"
            )
        return plan

    def _default_templates(self) -> Templates | None:
        directory = self.default_templates_dir
        if directory is not None and directory.is_dir():
            return Templates.from_directory(directory)
        return None


def check_name(name: object) -> None:
    """Check ``name`` can be a generator's name.

    Raises:
        GeneratorDefinitionError: if it isn't lowercase kebab-case.
    """
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise GeneratorDefinitionError(
            f"generator name {name!r} is not valid: use lowercase letters and digits,"
            " separated by single hyphens, starting with a letter (e.g. 'fastapi-router')"
        )


def _check_function(name: str, function: Callable[..., object]) -> None:
    """Check ``function`` can be called with the options and the context.

    Raises:
        GeneratorDefinitionError: if it can't.
    """
    try:
        signature = inspect.signature(function)
    except Exception:
        # Some functions written in C don't have one. And from Python 3.14, reading it evaluates
        # the annotations, which can fail in any way: Python itself never needs their values.
        return
    try:
        signature.bind(None, None)
    except TypeError as exc:
        raise GeneratorDefinitionError(
            f"generator {name!r}: its function must take two arguments, (opts, ctx),"
            f" but takes {signature}"
        ) from exc


def _description(function: Callable[..., object]) -> str:
    doc = inspect.getdoc(function)
    return " ".join(doc.split("\n\n")[0].split()) if doc else ""


@overload
def generator(
    name: str,
    *,
    description: str | None = None,
    templates: Templates | None = None,
) -> Callable[[GeneratorFunction[NoOptions]], Generator[NoOptions]]: ...


@overload
def generator[Opts](
    name: str,
    *,
    options: type[Opts],
    description: str | None = None,
    templates: Templates | None = None,
) -> Callable[[GeneratorFunction[Opts]], Generator[Opts]]: ...


def generator(
    name: str,
    *,
    options: type[Any] | None = None,
    description: str | None = None,
    templates: Templates | None = None,
) -> Callable[[GeneratorFunction[Any]], Generator[Any]]:
    """Turn a function ``(opts, ctx) -> Plan`` into a named :class:`Generator`.

    Example::

        @generator("license", options=LicenseOptions, description="Add a LICENSE file.")
        def license_file(opts: LicenseOptions, ctx: Context) -> Plan: ...

    Args:
        name: Lowercase kebab-case, e.g. ``"fastapi-router"``.
        options: A dataclass whose fields are the generator's options. If left out, the
            function receives a :class:`NoOptions` instance.
        description: One line for ``joinwright list``. Defaults to the first paragraph of
            the function's docstring.
        templates: Templates to use instead of the ``templates/`` directory next to the
            function's module.

    Raises:
        GeneratorDefinitionError: if the name is invalid, the options class is not a
            dataclass, uses an unsupported field type, or produces clashing flags, or the
            function doesn't take ``(opts, ctx)``.
    """
    if inspect.isfunction(name):  # @generator, without parentheses
        raise GeneratorDefinitionError(
            f'@generator needs a name: write @generator("my-generator") above {name.__name__}'
        )
    check_name(name)
    options_class: type[Any] = NoOptions if options is None else options
    try:
        option_specs(options_class)
    except GeneratorDefinitionError as exc:
        raise GeneratorDefinitionError(f"generator {name!r}: {exc}") from exc

    def decorate(function: GeneratorFunction[Any]) -> Generator[Any]:
        _check_function(name, function)
        return Generator(
            name=name,
            function=function,
            options=options_class,
            description=_description(function) if description is None else description,
            templates=templates,
        )

    return decorate
