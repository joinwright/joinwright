"""Running a generator by name: the Python equivalent of ``joinwright run``."""

import os
import traceback
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from joinwright._batch import Batch
from joinwright._discovery import Found, discover
from joinwright._engine import OnHandEdit, Result, apply_in, execute_in
from joinwright._exceptions import describe_exception
from joinwright._formatting import Formatter, load_formatter
from joinwright._generators import Context, Generator, module_file
from joinwright._manifest import RunKey
from joinwright._options import build_options
from joinwright._plan import Plan
from joinwright._regenerate import Regeneration
from joinwright._setups import Setup
from joinwright._workspace import Workspace
from joinwright.errors import GeneratorFailedError, JoinwrightError

__all__ = ["repeat_found", "run", "run_found"]


def run(
    name: str,
    *,
    project: str | os.PathLike[str] = ".",
    options: Mapping[str, object] | object | None = None,
    dry_run: bool,
    local: bool = True,
    formatting: bool = True,
    on_hand_edit: OnHandEdit = "stop",
    restore: bool = False,
) -> Result:
    """Find the generator ``name``, run it, and apply its plan to ``project``.

    Discovery is the same as the CLI's (built-ins, installed packages, project-local files).
    ``Result.warnings`` says if the generator replaces another one with the same name, and
    has the engine's warnings, e.g. about an edited file left unformatted.

    The run is recorded in ``.joinwright/manifest.toml``, with the options that differ
    from their defaults (ADR-0016). A file joinwright generated is updated if nobody
    changed it since; a file changed by hand stops the run, unless ``on_hand_edit`` says
    otherwise; a file deleted by hand is skipped with a warning (ADR-0017).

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
        on_hand_edit: What to do with a generated file changed by hand: ``"stop"`` (raise
            :class:`~joinwright.errors.HandEditError`), ``"keep"`` it as it is (listed in
            ``Result.kept``), or ``"overwrite"`` it, also files that exist with different
            content. Like the CLI's ``--keep`` and ``--overwrite``.
        restore: Whether to write generated files that were deleted by hand again, instead
            of skipping them (listed in ``Result.skipped``). Like ``--restore``.

    Raises:
        GeneratorNotFoundError: if there's no generator called ``name``.
        GeneratorLoadError: if it exists but couldn't be loaded.
        OptionsError: if the options are invalid.
        GeneratorFailedError: if the generator's own code raises an unexpected exception
            (the original is ``__cause__``).
        FormatError: if the configured formatter fails.
        HandEditError: if a generated file was changed by hand (and ``on_hand_edit`` is
            ``"stop"``), or exists with different content. Nothing is written.
        ManifestError: if ``.joinwright/manifest.toml`` can't be read.
        JoinwrightError: or a subclass, if the plan can't be applied. Nothing is written.
    """
    workspace = Workspace(project)
    discovery = discover(workspace.root, name=name, local=local)
    found = discovery.get(name)
    formatter = load_formatter(workspace.root) if formatting and local else None
    result = run_found(
        found,
        workspace,
        options=options,
        dry_run=dry_run,
        formatter=formatter,
        on_hand_edit=on_hand_edit,
        restore=restore,
    )
    return replace(result, warnings=(*discovery.warnings(name, running=True), *result.warnings))


def run_found(
    found: Found,
    workspace: Workspace,
    *,
    options: Mapping[str, object] | object | None,
    dry_run: bool,
    formatter: Formatter | None = None,
    on_hand_edit: OnHandEdit = "stop",
    restore: bool = False,
) -> Result:
    """Run an already discovered generator in ``workspace``, as :func:`run` does.

    For callers that discover generators themselves, like the CLI, which prints discovery
    warnings before running.
    """
    plan, opts = _plan(found, workspace, options)
    given = None
    if options is None or isinstance(options, Mapping):
        given = tuple(options or ())
    gen = found.generator
    key = RunKey.from_options(gen.name, gen.options, opts)
    return execute_in(
        workspace,
        plan,
        dry_run=dry_run,
        formatter=formatter,
        setup=Setup.of(key, gen.options, gen.identity, given),
        on_hand_edit=on_hand_edit,
        restore=restore,
    )


def repeat_found(
    found: Found,
    workspace: Workspace,
    recorded: RunKey,
    *,
    options: Mapping[str, object],
    formatter: Formatter | None,
    on_hand_edit: OnHandEdit,
    restore: bool,
    batch: Batch | None,
) -> tuple[RunKey, Result, Regeneration]:
    """Repeat the ``recorded`` run with ``options``, only in memory.

    Returns:
        The run's key now, its result, and its view of the manifest.
    """
    plan, opts = _plan(found, workspace, options)
    gen = found.generator
    key = RunKey.from_options(gen.name, gen.options, opts)
    result, regen = apply_in(
        workspace,
        plan,
        dry_run=False,
        formatter=formatter,
        setup=Setup.of(key, gen.options, gen.identity, None, replacing=recorded),
        on_hand_edit=on_hand_edit,
        restore=restore,
        batch=batch,
    )
    assert regen is not None  # there's a setup
    return key, result, regen


def _plan(
    found: Found, workspace: Workspace, options: Mapping[str, object] | object | None
) -> tuple[Plan, Any]:
    """Call the generator, and return its plan and the options it got."""
    gen = found.generator
    context = Context(workspace, gen.name)
    try:
        opts: Any = build_options(gen.options, options, generator=gen.name)  # its __post_init__
        return gen(opts, context), opts
    except JoinwrightError:
        raise
    except (Exception, SystemExit) as exc:  # sys.exit() would end joinwright, with no message
        raise GeneratorFailedError(
            f"generator {gen.name!r} failed: {describe_exception(exc)}",
            generator=gen.name,
            location=_location(exc, gen, workspace.root),
        ) from exc


def _location(exc: BaseException, gen: Generator[Any], root: Path) -> str | None:
    """Return the innermost place in the generator's own file where ``exc`` was raised."""
    file = module_file(gen)
    if file is None:
        return None
    file = file.resolve()
    frames = [
        frame
        for frame in traceback.extract_tb(exc.__traceback__)
        if Path(frame.filename).resolve() == file
    ]
    if not frames:
        return None
    frame = frames[-1]
    shown = file.relative_to(root).as_posix() if file.is_relative_to(root) else str(file)
    return f"{shown}, line {frame.lineno}, in {frame.name}"
