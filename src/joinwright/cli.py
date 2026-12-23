"""The ``joinwright`` command line: ``list``, ``show``, ``run``, ``status``, ``new-generator``.

Behavior and output follow ADR-0010: results (the diff, the table, ``show`` text, the
written files) go to stdout; messages (summaries, warnings, errors) go to stderr. Exit
codes are ``0`` success, ``1`` error, ``2`` usage error (including an unknown generator),
``3`` a conflict blocked the run.

``joinwright run`` is a Click group whose commands are the generators: each generator's
options dataclass becomes that command's flags (ADR-0007), next to ``run``'s own flags.
"""

import os
import re
import shlex
import shutil
import traceback
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

import click

from joinwright import __version__
from joinwright._new_generator import TESTS_DIR, check_new_name, scaffold
from joinwright.discovery import Discovery, Found, discover
from joinwright.engine import OnHandEdit, Result
from joinwright.errors import (
    ConflictError,
    GeneratorDefinitionError,
    GeneratorFailedError,
    GeneratorNotFoundError,
    JoinwrightError,
    OptionsError,
)
from joinwright.formatting import load_formatter
from joinwright.manifest import MANIFEST_PATH
from joinwright.options import OptionSpec, option_specs
from joinwright.runner import run_found
from joinwright.status import status, summarize
from joinwright.workspace import Workspace

__all__ = ["cli", "main"]

EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_CONFLICT = 3

_DEBUG = "joinwright.debug"
"""``ctx.meta`` key: whether ``--debug`` was given."""
_HAS_DEBUG = "joinwright.has_debug"
"""``ctx.meta`` key: whether the command has a ``--debug`` flag to suggest."""

_GAP = "   "
_HUNK = re.compile(r"@@ -\d+(?:,(?P<old>\d+))? \+\d+(?:,(?P<new>\d+))? @@")


# --- output helpers ----------------------------------------------------------------------


def _color() -> bool | None:
    """``False`` if ``NO_COLOR`` is set; otherwise let Click decide (color on a terminal)."""
    return False if os.environ.get("NO_COLOR") else None


def _out(message: str = "", *, nl: bool = True) -> None:
    click.echo(message, nl=nl, color=_color())


def _err(message: str = "") -> None:
    click.echo(message, err=True, color=_color())


def _warn(message: str) -> None:
    _err(f"{click.style('Warning:', fg='yellow')} {message}")


def _capitalize(message: str) -> str:
    return message[:1].upper() + message[1:]


def _sentence(message: str) -> str:
    message = _capitalize(message)
    return message if message.endswith((".", "?", "!")) else message + "."


def _exit_code(exc: JoinwrightError) -> int:
    if isinstance(exc, ConflictError):
        return EXIT_CONFLICT
    if isinstance(exc, GeneratorNotFoundError | OptionsError):
        return EXIT_USAGE
    return EXIT_ERROR


def _report(exc: JoinwrightError, ctx: click.Context) -> int:
    """Print ``exc`` as an error message (and the traceback with ``--debug``)."""
    debug = bool(ctx.meta.get(_DEBUG))
    code = _exit_code(exc)
    if debug:
        click.echo("".join(traceback.format_exception(exc)), err=True, nl=False)
    _err(f"Error: {_capitalize(str(exc))}")
    if isinstance(exc, GeneratorFailedError) and exc.location and not debug:
        _err(f"  in {exc.location}")
    if exc.hint:
        _err(exc.hint)
    if code == EXIT_ERROR and not debug and ctx.meta.get(_HAS_DEBUG):
        _err("(Run with --debug to see the full traceback.)")
    return code


def _plural(count: int, word: str = "file") -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


# --- the top-level group ---------------------------------------------------------------


class _JoinwrightGroup(click.Group):
    """The ``joinwright`` group; prints joinwright errors without a traceback."""

    def invoke(self, ctx: click.Context) -> Any:
        try:
            return super().invoke(ctx)
        except JoinwrightError as exc:
            ctx.exit(_report(exc, ctx))
        except SystemExit as exc:  # Click raises its own exception to exit
            # Other places that run a package's or a project's code handle this themselves. In
            # any that don't, it mustn't end the command without a word.
            error = JoinwrightError(f"code that joinwright ran called sys.exit({exc.code!r})")
            error.__cause__ = exc
            ctx.exit(_report(error, ctx))


@click.group(
    "joinwright",
    cls=_JoinwrightGroup,
    invoke_without_command=True,
)
@click.version_option(
    __version__, "--version", prog_name="joinwright", message="%(prog)s %(version)s"
)
@click.pass_context
def cli(ctx: click.Context) -> None:
    """Write code generators with safe, syntax-aware edits."""
    if ctx.invoked_subcommand is None:
        _out(ctx.get_help())


def _project_option() -> click.Option:
    return click.Option(
        ["--project"],
        type=click.Path(exists=True, file_okay=False, path_type=Path),
        default=Path("."),
        help="The project's root directory. Defaults to the current directory.",
    )


def _no_local_option() -> click.Option:
    return click.Option(
        ["--no-local"],
        is_flag=True,
        help="Run none of the project's own code: skip its .joinwright/generators/ and"
        " the formatter commands in its [tool.joinwright.format]. Generators from installed"
        " packages still load.",
    )


def _discovery_options(function: Any) -> Any:
    """Add ``--project`` and ``--no-local`` to ``list`` and ``show``."""
    function.__click_params__ = [
        *getattr(function, "__click_params__", []),
        _no_local_option(),
        _project_option(),
    ]
    return function


# --- list ------------------------------------------------------------------------------


@cli.command("list")
@_discovery_options
def list_command(project: Path, no_local: bool) -> None:
    """List available generators."""
    discovery = discover(project, local=not no_local)
    for warning in discovery.warnings():
        _warn(warning)
    rows = [
        (name, found.generator.description, found.source.label)
        for name, found in sorted(discovery.generators.items())
    ]
    _out(_table(rows, width=shutil.get_terminal_size().columns))


def _table(
    rows: Sequence[tuple[str, ...]],
    *,
    width: int,
    header: tuple[str, ...] = ("NAME", "DESCRIPTION", "SOURCE"),
    flexible: int = 1,
    minimum: int = 0,
) -> str:
    """Format rows in columns, cutting column ``flexible`` so lines fit in ``width``.

    The column is never cut below ``minimum`` characters: in a narrow terminal, lines
    run past the width rather than cutting it to nothing useful.
    """
    widths = [max(len(row[i]) for row in [header, *rows]) for i in range(len(header))]
    room = width - sum(widths) + widths[flexible] - (len(header) - 1) * len(_GAP)
    room = max(room, minimum)
    widths[flexible] = max(len(header[flexible]), min(widths[flexible], room))
    lines = []
    for row in [header, *rows]:
        cells = list(row)
        if len(cells[flexible]) > widths[flexible]:
            cells[flexible] = cells[flexible][: widths[flexible] - 1].rstrip() + "…"
        padded = [f"{cell:<{widths[i]}}" for i, cell in enumerate(cells[:-1])]
        lines.append(_GAP.join([*padded, cells[-1]]))
    return "\n".join(lines)


# --- status ----------------------------------------------------------------------------


@cli.command("status", params=[_project_option()])
def status_command(project: Path) -> None:
    """Show what joinwright generated and what changed by hand since."""
    entries = status(project)
    if entries is None:
        _err(f"No {MANIFEST_PATH}; joinwright hasn't recorded anything in this project yet.")
        return
    rows = [
        (entry.path, entry.generator, entry.what, _state(entry.state, entry.stale))
        for entry in entries
    ]
    if rows:
        header = ("PATH", "GENERATOR", "WHAT", "STATE")
        width = shutil.get_terminal_size().columns
        _out(_table(rows, width=width, header=header, flexible=2, minimum=24))
        _err()
    _err(summarize(entries))


def _state(state: str, stale: bool) -> str:
    return f"{state}, no longer generated" if stale else state


# --- show ------------------------------------------------------------------------------


@cli.command("show")
@click.argument("generator")
@_discovery_options
def show_command(generator: str, project: Path, no_local: bool) -> None:
    """Show a generator's description and options."""
    discovery = discover(project, name=generator, local=not no_local)
    for warning in discovery.warnings(generator):
        _warn(warning)
    found = discovery.get(generator)
    gen = found.generator
    _out(f"{gen.name}: {gen.description}" if gen.description else gen.name)
    _out(f"Source: {_source_detail(found)}")
    _out()
    command = click.Command(
        gen.name, params=_option_params(found), add_help_option=False, no_args_is_help=False
    )
    with click.Context(command, info_name=f"joinwright run {gen.name}") as ctx:
        _out(command.get_help(ctx))


def _source_detail(found: Found) -> str:
    source = found.source
    module = found.generator.function.__module__
    if source.kind == "builtin":
        return f"built-in ({module})"
    if source.kind == "project":
        return f"project ({source.detail})"
    return f"{source.detail} ({module})"


# --- options as flags ------------------------------------------------------------------


def _option_params(found: Found) -> list[click.Parameter]:
    return [_option(spec) for spec in option_specs(found.generator.options)]


def _option(spec: OptionSpec) -> click.Option:
    """Turn one generator option into a Click option (ADR-0007)."""
    kwargs: dict[str, Any] = {"help": spec.help or None, "required": spec.required}
    declarations = [spec.flag, spec.name]
    match spec.kind:
        case "bool":
            declarations = ["/".join(spec.flags), spec.name]
        case "int":
            kwargs["type"] = click.INT
        case "float":
            kwargs["type"] = click.FLOAT
        case "path":
            kwargs["type"] = click.Path(path_type=Path)
        case "enum":
            kwargs["type"] = click.Choice([str(member.value) for member in spec.type])
        case "list":
            kwargs["type"] = click.STRING
            kwargs["multiple"] = True
        case _:
            kwargs["type"] = click.STRING
    if not spec.required and spec.default is not None and spec.default != []:
        # Only shown in --help: values Click fills in from defaults are dropped again (see
        # _option_values), so the dataclass's own defaults and default factories apply.
        default = spec.default
        kwargs["default"] = str(default.value) if isinstance(default, Enum) else default
        kwargs["show_default"] = True
    return click.Option(declarations, **kwargs)


def _option_values(ctx: click.Context, found: Found, params: dict[str, Any]) -> dict[str, Any]:
    """Return the generator option values given on the command line, as option types."""
    values: dict[str, Any] = {}
    for spec in option_specs(found.generator.options):
        source = ctx.get_parameter_source(spec.name)
        if source in (None, click.core.ParameterSource.DEFAULT):
            continue
        value = params[spec.name]
        if spec.kind == "enum":
            value = next(member for member in spec.type if str(member.value) == value)
        elif spec.kind == "list":
            value = list(value)
        values[spec.name] = value
    return values


# --- run -------------------------------------------------------------------------------


@dataclass(frozen=True)
class _RunSettings:
    """``run``'s own flags, read before the generator's command exists."""

    project: str = "."
    local: bool = True
    debug: bool = False


def _prescan(args: Sequence[str]) -> _RunSettings:
    """Find ``--project``, ``--no-local`` and ``--debug`` among a generator's arguments.

    Discovery needs the project and ``--no-local`` to build the generator's command, before
    Click has parsed (and checked) them; Click parses them again afterwards.
    """
    project, local, debug = ".", True, False
    args = list(args)
    for index, arg in enumerate(args):
        if arg == "--":
            break
        if arg == "--project" and index + 1 < len(args):
            project = args[index + 1]
        elif arg.startswith("--project="):
            project = arg.removeprefix("--project=")
        elif arg == "--no-local":
            local = False
        elif arg == "--debug":
            debug = True
    return _RunSettings(project, local, debug)


class _RunGroup(click.Group):
    """``joinwright run``: one command per generator, found by discovery."""

    def resolve_command(
        self, ctx: click.Context, args: list[str]
    ) -> tuple[str | None, click.Command | None, list[str]]:
        name, rest = args[0], args[1:]
        settings = _prescan(rest)
        ctx.meta[_DEBUG] = settings.debug
        ctx.meta[_HAS_DEBUG] = True
        discovery = discover(Path(settings.project), name=name, local=settings.local)
        found = discovery.get(name)
        return name, _run_command(found, discovery), rest

    def get_command(self, ctx: click.Context, cmd_name: str) -> click.Command | None:
        discovery = discover(Path("."), name=cmd_name)
        found = discovery.generators.get(cmd_name)
        return _run_command(found, discovery) if found else None

    def list_commands(self, ctx: click.Context) -> list[str]:
        return sorted(discover(Path(".")).generators)

    def format_commands(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        discovery = discover(Path("."))
        rows = [
            (name, found.generator.description)
            for name, found in sorted(discovery.generators.items())
        ]
        with formatter.section("Generators"):
            formatter.write_dl(rows)


@cli.group("run", cls=_RunGroup, subcommand_metavar="GENERATOR [OPTIONS]...")
def run_command() -> None:
    """Run a generator."""


def _write_params() -> list[click.Parameter]:
    """The flags of the commands that write files, before their own and ``--debug``."""
    return [
        click.Option(["--dry-run"], is_flag=True, help="Show the diff and write nothing."),
        _project_option(),
        _no_local_option(),
        click.Option(
            ["--no-format"],
            is_flag=True,
            help="Don't run the formatters configured in [tool.joinwright.format].",
        ),
    ]


def _debug_option() -> click.Option:
    return click.Option(["--debug"], is_flag=True, help="Show the full traceback on errors.")


def _run_params() -> list[click.Parameter]:
    return [
        *_write_params(),
        click.Option(
            ["--overwrite"],
            is_flag=True,
            help="Replace generated files changed by hand, and files that exist with"
            " different content, with the new output.",
        ),
        click.Option(
            ["--keep"],
            is_flag=True,
            help="Leave generated files changed by hand as they are; write the rest.",
        ),
        click.Option(
            ["--restore"], is_flag=True, help="Create generated files deleted by hand again."
        ),
        _debug_option(),
    ]


def _run_command(found: Found, discovery: Discovery) -> click.Command:
    gen = found.generator

    def callback(**params: Any) -> None:
        ctx = click.get_current_context()
        if params["keep"] and params["overwrite"]:
            raise click.UsageError("--keep and --overwrite can't be used together.", ctx)
        on_hand_edit: OnHandEdit = "keep" if params["keep"] else "stop"
        if params["overwrite"]:
            on_hand_edit = "overwrite"
        for warning in discovery.warnings(gen.name, running=True):
            _warn(warning)
        workspace = Workspace(params["project"])
        # --no-local runs none of the project's code, so its formatter commands are skipped
        # too (ADR-0009); --no-format only turns formatting off.
        skip = params["no_format"] or params["no_local"]
        formatter = None if skip else load_formatter(workspace.root)
        try:
            result = run_found(
                found,
                workspace,
                options=_option_values(ctx, found, params),
                dry_run=params["dry_run"],
                formatter=formatter,
                on_hand_edit=on_hand_edit,
                restore=params["restore"],
            )
        except OptionsError as exc:
            raise click.UsageError(_sentence(str(exc)), ctx) from exc
        _print_result(result, project=params["project"])

    return click.Command(
        gen.name,
        params=[*_option_params(found), *_run_params()],
        callback=callback,
        help=gen.description or None,
        short_help=gen.description or None,
        no_args_is_help=False,
    )


def _print_result(result: Result, *, project: Path) -> None:
    for warning in result.warnings:
        _warn(warning)
    manifest = _manifest_note(result)
    kept = f"{_plural(len(result.kept))} kept as changed by hand" if result.kept else ""
    if not result.has_changes:
        if kept:
            _err(f"Nothing written; {kept}.{manifest}")
        else:
            _err(f"Nothing to change; the project is already up to date.{manifest}")
        return
    created = [change.path for change in result.changes if change.kind == "create"]
    modified = [change.path for change in result.changes if change.kind == "modify"]
    if result.dry_run:
        _out(_color_diff(result.diff), nl=False)
        parts = [f"create {_counted(created)}" if created else ""]
        parts.append(f"modify {_counted(modified)}" if modified else "")
        _err()
        _err(f"Dry run: would {' and '.join(p for p in parts if p)}. Nothing was written.")
        return
    for change in result.changes:
        verb, color = ("created", "green") if change.kind == "create" else ("modified", "yellow")
        _out(f"{click.style(f'{verb:<9}', fg=color)}{change.path}")
    parts = [f"created {_plural(len(created))}" if created else ""]
    parts.append(f"modified {_plural(len(modified))}" if modified else "")
    where = "" if project.resolve() == Path.cwd().resolve() else f" in {project}"
    _err()
    done = _capitalize(" and ".join(p for p in parts if p)) + where
    _err(f"{done}; {kept}.{manifest}" if kept else f"{done}.{manifest}")


def _manifest_note(result: Result) -> str:
    """`` Updated .joinwright/manifest.toml.`` after a real run that changed it."""
    if result.dry_run or not result.manifest_updated:
        return ""
    if result.recorded and not result.has_changes:
        return f" Recorded {_plural(result.recorded, 'existing file')} in {MANIFEST_PATH}."
    return f" Updated {MANIFEST_PATH}."


def _counted(paths: list[str], *, limit: int = 3) -> str:
    """``"1 file (LICENSE)"``; paths are left out when there are more than ``limit``."""
    count = _plural(len(paths))
    return f"{count} ({', '.join(paths)})" if len(paths) <= limit else count


def _color_diff(diff: str) -> str:
    """Color a unified diff: headers bold, ``@@`` cyan, added green, removed red.

    Hunk headers give the number of lines in each hunk, so a removed line ``-- x`` (shown
    as ``--- x``) isn't mistaken for a file header.
    """
    colored = []
    old = new = 0  # lines left in the current hunk
    for line in diff.split("\n"):  # not splitlines(): content may contain \f, \x1c, etc.
        if old > 0 or new > 0:
            if line.startswith("-"):
                old -= 1
                line = click.style(line, fg="red")
            elif line.startswith("+"):
                new -= 1
                line = click.style(line, fg="green")
            elif line.startswith(" "):
                old, new = old - 1, new - 1
        elif match := _HUNK.match(line):
            old, new = int(match["old"] or 1), int(match["new"] or 1)
            line = click.style(line, fg="cyan")
        elif line.startswith(("--- ", "+++ ")):
            line = click.style(line, bold=True)
        colored.append(line)
    return "\n".join(colored)


# --- new-generator ---------------------------------------------------------------------


@cli.command("new-generator", params=[*_write_params(), _debug_option()])
@click.argument("name")
@click.pass_context
def new_generator_command(
    ctx: click.Context,
    name: str,
    dry_run: bool,
    project: Path,
    no_local: bool,
    no_format: bool,
    debug: bool,
) -> None:
    """Create a generator in this project, with a template and tests to start from.

    NAME is the generator's name, e.g. fastapi-router. The files are yours to edit:
    joinwright doesn't record or update them.
    """
    ctx.meta[_DEBUG] = debug
    ctx.meta[_HAS_DEBUG] = True
    workspace = Workspace(project)
    try:
        warnings = check_new_name(name, discover(workspace.root, name=name, local=not no_local))
    except GeneratorDefinitionError as exc:
        raise click.UsageError(_sentence(str(exc)), ctx) from exc
    for warning in warnings:
        _warn(warning)
    formatter = None if no_format or no_local else load_formatter(workspace.root)
    result = scaffold(name, workspace, dry_run=dry_run, formatter=formatter)
    _print_result(result, project=project)
    if result.has_changes and not dry_run:
        here = workspace.root == Path.cwd().resolve()
        run = f"joinwright run {name} --help"
        if not here:
            run += f" --project {_quoted(project.as_posix())}"
        tests = TESTS_DIR if here else (project / TESTS_DIR).as_posix()
        _err(f"Try it with '{run}', and test it with 'pytest {_quoted(tests)}'.")


def _quoted(argument: str) -> str:
    """``argument`` as a shell word, in double quotes if needed: the command is in single."""
    if shlex.quote(argument) == argument:
        return argument
    return '"' + re.sub(r'([\\"$`])', r"\\\1", argument) + '"'


# --- entry point -----------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    """Run the joinwright command line.

    Args:
        argv: The arguments, without the program name. Defaults to ``sys.argv[1:]``.

    Returns:
        The process exit code.
    """
    code: str | int | None = 0
    try:
        cli.main(args=None if argv is None else list(argv), prog_name="joinwright")
    except SystemExit as exc:  # Click always exits; with an int, or None for success
        code = exc.code
    return int(code or 0)
