"""Running a generator by name: the Python equivalent of ``joinwright run``."""

import os
import traceback
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from joinwright.discovery import Found, discover
from joinwright.engine import Result, execute_in
from joinwright.errors import GeneratorFailedError, JoinwrightError
from joinwright.formatting import Formatter, load_formatter
from joinwright.generators import Context, Generator
from joinwright.options import build_options
from joinwright.workspace import Workspace

__all__ = ["run", "run_found"]


def run(
    name: str,
    *,
    project: str | os.PathLike[str] = ".",
    options: Mapping[str, object] | object | None = None,
    dry_run: bool,
    local: bool = True,
    formatting: bool = True,
) -> Result:
    """Find the generator ``name``, run it, and apply its plan to ``project``.

    Discovery is the same as the CLI's (built-ins, installed packages, project-local files).
    ``Result.warnings`` says if the generator replaces another one with the same name, and
    has the engine's warnings, e.g. about an edited file left unformatted.

    Example::

        result = joinwright.run("license", options={"holder": "Ada", "year": 2026}, dry_run=True)
        print(result.diff)

    Args:
        name: The generator's name.
        project: The project root. Defaults to the current directory.
        options: A mapping from option names to values of the option's type (no string
            parsing), or an instance of the generator's options class. ``None`` for none.
        dry_run: If true, compute the changes and diff but write nothing. Required.
        local: Whether to run the project's own code: its project-local generators and the
            formatter commands in its ``[tool.joinwright.format]``. ``local=False`` runs
            neither (ADR-0009), like ``--no-local``.
        formatting: Whether to format written files with the commands configured in the
            project's ``[tool.joinwright.format]`` (ADR-0011). Without that table, or with
            ``local=False``, nothing is formatted either way.

    Raises:
        GeneratorNotFoundError: if there's no generator called ``name``.
        GeneratorLoadError: if it exists but couldn't be loaded.
        OptionsError: if the options are invalid.
        GeneratorFailedError: if the generator's own code raises an unexpected exception
            (the original is ``__cause__``).
        FormatError: if the configured formatter fails.
        JoinwrightError: or a subclass, if the plan can't be applied. Nothing is written.
    """
    workspace = Workspace(project)
    discovery = discover(workspace.root, name=name, local=local)
    found = discovery.get(name)
    formatter = load_formatter(workspace.root) if formatting and local else None
    result = run_found(found, workspace, options=options, dry_run=dry_run, formatter=formatter)
    return replace(result, warnings=(*discovery.warnings(name, running=True), *result.warnings))


def run_found(
    found: Found,
    workspace: Workspace,
    *,
    options: Mapping[str, object] | object | None,
    dry_run: bool,
    formatter: Formatter | None = None,
) -> Result:
    """Run an already discovered generator in ``workspace``, as :func:`run` does.

    For callers that discover generators themselves, like the CLI, which prints discovery
    warnings before running.
    """
    gen = found.generator
    opts: Any = build_options(gen.options, options, generator=gen.name)
    context = Context(workspace, gen.name)
    try:
        plan = gen(opts, context)
    except JoinwrightError:
        raise
    except Exception as exc:
        raise GeneratorFailedError(
            f"generator {gen.name!r} failed: {type(exc).__name__}: {exc}",
            generator=gen.name,
            location=_location(exc, gen, workspace.root),
        ) from exc
    return execute_in(workspace, plan, dry_run=dry_run, formatter=formatter)


def _location(exc: BaseException, gen: Generator[Any], root: Path) -> str | None:
    """Return the innermost place in the generator's own file where ``exc`` was raised."""
    module_file = gen.module_file
    if module_file is None:
        return None
    module_file = module_file.resolve()
    frames = [
        frame
        for frame in traceback.extract_tb(exc.__traceback__)
        if Path(frame.filename).resolve() == module_file
    ]
    if not frames:
        return None
    frame = frames[-1]
    shown = (
        module_file.relative_to(root).as_posix()
        if module_file.is_relative_to(root)
        else str(module_file)
    )
    return f"{shown}, line {frame.lineno}, in {frame.name}"
