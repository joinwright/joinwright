"""Helpers for testing generators (ADR-0023).

:class:`Project` is a project to run a generator in, usually in pytest's ``tmp_path``;
:func:`assert_snapshot` compares text, such as a run's diff, with a file::

    from pathlib import Path

    from joinwright.testing import Project, assert_snapshot


    def test_adds_a_license(tmp_path: Path) -> None:
        project = Project(tmp_path)
        options = {"holder": "Ada", "year": 2026}
        result = project.run("license", options=options)
        assert result.changed_paths == ("LICENSE",)
        assert "Copyright (c) 2026 Ada" in project.read("LICENSE")
        assert_snapshot(result.diff, Path(__file__).parent / "snapshots" / "license.diff")
        project.assert_idempotent("license", options=options)

Nothing here needs pytest: a failed check is a plain :class:`AssertionError`.
"""

import os
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from joinwright._diff import unified_diff
from joinwright._discovery import LOCAL_DIR, Found, Source, discover
from joinwright._engine import OnHandEdit, Result
from joinwright._formatting import load_formatter
from joinwright._generators import Generator
from joinwright._manifest import MANIFEST_PATH
from joinwright._runner import run_found
from joinwright._workspace import FileChange, Workspace
from joinwright.errors import JoinwrightError

__all__ = ["UPDATE_SNAPSHOTS", "Project", "assert_snapshot"]

UPDATE_SNAPSHOTS = "JOINWRIGHT_UPDATE_SNAPSHOTS"
"""The environment variable that makes :func:`assert_snapshot` write the files instead,
unless it's empty or ``0``."""


class Project:
    """A project to run a generator in.

    The project's formatter commands and :meth:`python` find the tools installed next to the
    Python that runs the tests, such as ``ruff``, even if its environment isn't activated.

    Args:
        root: The project's directory, e.g. pytest's ``tmp_path``. Created if it doesn't
            exist. To start from an existing project, copy it first
            (:func:`shutil.copytree`) and pass the copy.
        files: Files to write there first: project-relative paths with forward slashes, and
            their text.
        generators_from: The root of the project whose project-local generators
            (``.joinwright/generators/``) :meth:`run` finds by name. Defaults to ``root``.

    Raises:
        ValueError: if ``generators_from`` has no ``.joinwright/generators`` directory.
    """

    def __init__(
        self,
        root: str | os.PathLike[str],
        files: Mapping[str, str] | None = None,
        *,
        generators_from: str | os.PathLike[str] | None = None,
    ) -> None:
        self.root = Path(root).absolute()
        """The project's directory."""
        self._generators_from = self.root
        if generators_from is not None:
            self._generators_from = Path(generators_from).absolute()
            if not (self._generators_from / LOCAL_DIR).is_dir():
                raise ValueError(
                    f"generators_from must be the root of a project with a {LOCAL_DIR}"
                    f" directory; {str(self._generators_from)!r} has none"
                )
        self.root.mkdir(parents=True, exist_ok=True)
        for path, text in (files or {}).items():
            self.write(path, text)

    def read(self, path: str) -> str:
        """Return the text of the file ``path``, exactly as it is on disk.

        Raises:
            FileNotFoundError: if it doesn't exist.
            InvalidPathError: if ``path`` is absolute, or leaves the project, also through a
                symbolic link.
        """
        return self._path(path).read_text(encoding="utf-8", newline="")

    def write(self, path: str, text: str) -> None:
        """Write ``text`` to the file ``path`` exactly as given, creating its directory.

        Raises:
            InvalidPathError: if ``path`` is absolute, or leaves the project, also through a
                symbolic link.
        """
        file = self._path(path)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8", newline="")

    def _path(self, path: str) -> Path:
        workspace = Workspace(self.root)  # follows links only inside the project, as a run does
        return workspace.root / workspace.real_path(path)

    def run(
        self,
        generator: str | Generator[Any],
        *,
        options: Mapping[str, object] | object | None = None,
        dry_run: bool = False,
        local: bool = True,
        formatting: bool = True,
        on_hand_edit: OnHandEdit = "stop",
        restore: bool = False,
    ) -> Result:
        """Run a generator in the project, like :func:`joinwright.run`.

        Args:
            generator: The generator, or its name. A name is looked up like the CLI does,
                with project-local generators from ``generators_from``.
            options: As for :func:`joinwright.run`, like the other arguments.
            dry_run: Unlike :func:`joinwright.run`, this writes the files by default.
            local: Whether to run the projects' own code: project-local generators, and the
                project's formatter commands.
            formatting: Whether to format files with the project's formatter commands.
            on_hand_edit: What to do with a generated file changed by hand.
            restore: Whether to create generated files deleted by hand again.

        Raises:
            JoinwrightError: or a subclass, as :func:`joinwright.run` does.
            TypeError: if ``generator`` is neither, e.g. a function without ``@generator``.
        """
        workspace = Workspace(self.root)
        warnings: list[str] = []
        if isinstance(generator, Generator):
            found = Found(generator, Source("package"))
        elif not isinstance(generator, str):
            hint = "; is its @generator decorator missing?" if callable(generator) else ""
            raise TypeError(
                f"expected a generator or its name, not a {type(generator).__name__}{hint}"
            )
        else:
            discovery = discover(self._generators_from, name=generator, local=local)
            found = discovery.get(generator)
            warnings = discovery.warnings(generator, running=True)
        formatter = load_formatter(workspace.root) if formatting and local else None
        if formatter is not None:
            formatter = replace(formatter, env=_environment())
        result = run_found(
            found,
            workspace,
            options=options,
            dry_run=dry_run,
            formatter=formatter,
            on_hand_edit=on_hand_edit,
            restore=restore,
        )
        return replace(result, warnings=(*warnings, *result.warnings))

    def assert_idempotent(
        self,
        generator: str | Generator[Any],
        *,
        options: Mapping[str, object] | object | None = None,
    ) -> None:
        """Run a generator, and check that running it again would change nothing.

        The second run is a dry run. It must change no file and nothing in the manifest, and
        give no warning the first run didn't.

        Raises:
            AssertionError: if it would, with the diff and the new warnings; or if the second
                run fails, with its error, which is also the ``__cause__``.
            JoinwrightError: or a subclass, if the first run fails, as :meth:`run` does.
        """
        __tracebackhide__ = True  # pytest shows the test's line, not this method
        first = self.run(generator, options=options)
        name = generator.name if isinstance(generator, Generator) else generator
        again = f"running {name!r} a second time"
        try:
            second = self.run(generator, options=options, dry_run=True)
        except JoinwrightError as exc:
            raise AssertionError(f"{again} fails:\n\n{type(exc).__name__}: {exc}") from exc
        problems = []
        if second.has_changes:
            problems.append(f"{again} changes the project again:\n\n{second.diff.rstrip()}")
        warnings = [warning for warning in second.warnings if warning not in first.warnings]
        if warnings:
            problems.append(f"{again} gives new warnings:\n\n" + "\n".join(warnings))
        if second.manifest_updated and not problems:
            problems.append(f"{again} changes {MANIFEST_PATH}, but no other file")
        if problems:
            raise AssertionError("\n\n".join(problems))

    def python(self, *args: str, timeout: float = 60) -> str:
        """Run Python in the project, e.g. ``project.python("-m", "pytest")``.

        It's the Python that runs the tests, with its installed packages. The environment
        variables of pytest and coverage, and ``JOINWRIGHT_UPDATE_SNAPSHOTS``, are left out,
        so the project's own tests run as they would for its developers.

        Args:
            *args: Python's arguments.
            timeout: Seconds it may take.

        Returns:
            What it wrote to stdout and stderr.

        Raises:
            AssertionError: if it fails or takes too long, with what it wrote.
        """
        __tracebackhide__ = True
        environment = {
            key: value
            for key, value in _environment().items()
            if not key.startswith(("PYTEST", "COV")) and key != UPDATE_SNAPSHOTS
        }
        shown = " ".join(["python", *args])
        try:
            done = subprocess.run(
                [sys.executable, *args],
                cwd=self.root,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            output = _decode(exc.output or b"")
            raise AssertionError(
                f"`{shown}` didn't finish within {timeout:g} seconds:\n\n{output}"
            ) from None
        output = _decode(done.stdout)
        if done.returncode != 0:
            raise AssertionError(f"`{shown}` failed with exit code {done.returncode}:\n\n{output}")
        return output


def assert_snapshot(text: str, path: str | os.PathLike[str]) -> None:
    """Check that ``text`` is exactly the content of the file ``path``.

    Run the tests with ``JOINWRIGHT_UPDATE_SNAPSHOTS=1`` to write the files instead, then
    review what changed. Line endings count, so keep git from converting them, with
    ``snapshots/** -text`` in ``.gitattributes``.

    Raises:
        AssertionError: if it isn't, with a diff, or if the file doesn't exist or isn't UTF-8.
    """
    __tracebackhide__ = True
    file = Path(path).absolute()
    if os.environ.get(UPDATE_SNAPSHOTS, "") not in ("", "0"):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8", newline="")
        return
    shown = file.relative_to(Path.cwd()) if file.is_relative_to(Path.cwd()) else file
    if not file.exists():
        raise AssertionError(
            f"there's no snapshot {shown}; run the tests with {UPDATE_SNAPSHOTS}=1 to create it"
        )
    try:
        expected = file.read_text(encoding="utf-8", newline="")
    except UnicodeDecodeError as exc:
        raise AssertionError(
            f"the snapshot {shown} isn't UTF-8 text; run the tests with {UPDATE_SNAPSHOTS}=1 to"
            " write it again"
        ) from exc
    if text != expected:
        diff = unified_diff([FileChange("", expected, text)]).split("\n", 2)[2]
        visible = diff.replace("\r", "\\r")
        raise AssertionError(
            f"the text doesn't match {shown}:\n\n--- snapshot\n+++ actual\n{visible}\n"
            f"If the new text is right, run the tests again with {UPDATE_SNAPSHOTS}=1 and"
            " review the change."
        )


def _environment() -> dict[str, str]:
    """This process's environment, with the running Python's directory first on ``PATH``."""
    path = os.environ.get("PATH")
    directory = str(Path(sys.executable).parent)
    return {**os.environ, "PATH": os.pathsep.join([directory, path]) if path else directory}


def _decode(output: bytes) -> str:
    return output.decode("utf-8", errors="replace").replace("\r\n", "\n")
