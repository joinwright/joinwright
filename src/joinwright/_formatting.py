"""Formatting generated files with the project's own formatter commands (ADR-0011).

Formatting is off unless the project configures it in ``pyproject.toml``::

    [tool.joinwright.format]
    "*.py" = ["ruff", "format", "--stdin-filename", "{path}", "-"]

Each key is a glob pattern, matched against the project-relative path of each written file
like :meth:`pathlib.PurePath.match` (so ``"*.py"`` matches ``app/main.py``); the first
matching pattern wins. Its command gets the file's text on stdin and must write the
formatted text to stdout. ``{path}`` in an argument is replaced by the file's
project-relative path. Commands run in the project directory, and are stopped after
:data:`TIMEOUT` seconds.
"""

import shlex
import subprocess
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from joinwright.errors import FormatError

__all__ = ["TIMEOUT", "CommandFormatter", "Formatter", "load_formatter"]

TIMEOUT = 60.0
"""Seconds a formatter command may run for one file before it's stopped."""

type Formatter = Callable[[str, str], str]
"""A function ``(path, text) -> formatted text`` applied to each file a plan writes."""

_CONFIG = "[tool.joinwright.format]"
_SKIP_HINT = (
    "Fix the command in [tool.joinwright.format] in pyproject.toml, or run with --no-format."
)


@dataclass(frozen=True)
class CommandFormatter:
    """Formats files by piping them through external commands, as configured.

    Args:
        root: The project directory; commands run in it.
        commands: ``(pattern, command)`` pairs, in order of precedence.
        timeout: Seconds a command may run for one file.
        env: The commands' environment variables; ``None`` for this process's.
    """

    root: Path
    commands: tuple[tuple[str, tuple[str, ...]], ...]
    timeout: float = TIMEOUT
    env: Mapping[str, str] | None = field(default=None, repr=False, hash=False)

    def __call__(self, path: str, text: str) -> str:
        """Return ``text`` formatted by the first command whose pattern matches ``path``.

        Raises:
            FormatError: if the command can't be started, exits with an error, takes longer
                than :attr:`timeout`, or writes something other than UTF-8 text.
        """
        for pattern, command in self.commands:
            if PurePosixPath(path).match(pattern):
                return self._run(path, [arg.replace("{path}", path) for arg in command], text)
        return text

    def _run(self, path: str, argv: list[str], text: str) -> str:
        shown = shlex.join(argv)
        try:
            completed = subprocess.run(  # the project configured this command
                argv,
                input=text.encode("utf-8"),
                capture_output=True,
                cwd=self.root,
                env=self.env,
                check=False,
                timeout=self.timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise FormatError(
                f"the formatter for {path!r}, `{shown}`, didn't finish within"
                f" {self.timeout:g} seconds",
                hint=_SKIP_HINT,
            ) from exc
        except OSError as exc:
            raise FormatError(
                f"can't run the formatter for {path!r}, `{shown}`: {exc.strerror or exc}",
                hint=_SKIP_HINT,
            ) from exc
        if completed.returncode != 0:
            stderr = completed.stderr.decode("utf-8", errors="replace").strip()
            detail = f": {stderr}" if stderr else ""
            raise FormatError(
                f"the formatter for {path!r}, `{shown}`, exited with code"
                f" {completed.returncode}{detail}",
                hint=_SKIP_HINT,
            )
        try:
            return completed.stdout.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise FormatError(
                f"the formatter for {path!r}, `{shown}`, wrote output that isn't UTF-8",
                hint=_SKIP_HINT,
            ) from exc


def load_formatter(project: str | Path, text: str | None = None) -> CommandFormatter | None:
    """Return the formatter configured in the project's ``pyproject.toml``, if any.

    Returns ``None`` if there's no ``pyproject.toml`` or no ``[tool.joinwright.format]``
    table, or the table is empty. ``text`` is the file's text, if it isn't on disk yet.

    Raises:
        FormatError: if ``pyproject.toml`` isn't valid TOML or the table is malformed.
    """
    root = Path(project)
    pyproject = root / "pyproject.toml"
    if text is None and not pyproject.is_file():
        return None
    try:
        config = tomllib.loads(pyproject.read_text(encoding="utf-8") if text is None else text)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise FormatError(
            f"can't read pyproject.toml: {exc}",
            hint="Fix it and run again, or run with --no-format.",
        ) from exc
    table = config.get("tool", {}).get("joinwright", {}).get("format")
    if table is None:
        return None
    if not isinstance(table, dict):
        raise FormatError(f"{_CONFIG} in pyproject.toml must be a table of pattern = command")
    commands: list[tuple[str, tuple[str, ...]]] = []
    for pattern, command in table.items():
        if (
            not isinstance(command, list)
            or not command
            or not all(isinstance(arg, str) for arg in command)
        ):
            raise FormatError(
                f"{_CONFIG} in pyproject.toml: the command for {pattern!r} must be a non-empty"
                ' list of strings, e.g. ["ruff", "format", "-"]'
            )
        commands.append((pattern, tuple(command)))
    return CommandFormatter(root, tuple(commands)) if commands else None
