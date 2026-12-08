"""Running a generator by name: the Python equivalent of ``joinwright run``."""

import os
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from joinwright.discovery import Found, discover
from joinwright.engine import Result, execute_in
from joinwright.errors import GeneratorFailedError, JoinwrightError
from joinwright.generators import Context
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
) -> Result:
    """Find the generator ``name``, run it, and apply its plan to ``project``.

    Discovery is the same as the CLI's (built-ins, installed packages, project-local files).
    ``Result.warnings`` says if the generator replaces another one with the same name.

    Example::

        result = joinwright.run("license", options={"holder": "Ada", "year": 2026}, dry_run=True)
        print(result.diff)

    Args:
        name: The generator's name.
        project: The project root. Defaults to the current directory.
        options: A mapping from option names to values of the option's type (no string
            parsing), or an instance of the generator's options class. ``None`` for none.
        dry_run: If true, compute the changes and diff but write nothing. Required.
        local: Whether to load project-local generators.

    Raises:
        GeneratorNotFoundError: if there's no generator called ``name``.
        GeneratorLoadError: if it exists but couldn't be loaded.
        OptionsError: if the options are invalid.
        GeneratorFailedError: if the generator's own code raises an unexpected exception
            (the original is ``__cause__``).
        JoinwrightError: or a subclass, if the plan can't be applied. Nothing is written.
    """
    workspace = Workspace(project)
    discovery = discover(workspace.root, name=name, local=local)
    found = discovery.get(name)
    result = run_found(found, workspace, options=options, dry_run=dry_run)
    return replace(result, warnings=tuple(discovery.warnings(name, running=True)))


def run_found(
    found: Found,
    workspace: Workspace,
    *,
    options: Mapping[str, object] | object | None,
    dry_run: bool,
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
            f"generator {gen.name!r} failed: {type(exc).__name__}: {exc}", generator=gen.name
        ) from exc
    return execute_in(workspace, plan, dry_run=dry_run)
