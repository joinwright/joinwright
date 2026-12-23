"""Regenerate the command output and example files shown in the docs.

The documents are README.md, docs/showcase.md and docs/authoring.md. They show *sessions*:
real runs of commands. A session is a ``console`` code block preceded by a marker naming a
fixture project in ``examples/showcase/``, or a path from there to one::

    <!-- session: starter -->
    ```console
    $ joinwright run license --holder "Ada Lovelace" --year 2026 --dry-run
    ...output, generated...
    ```

The lines starting with ``$ `` are written by hand. Everything else in the block is
generated: the script copies the fixture project to a temporary directory and runs the
commands there in order, in a shell, as a user would type them. stdout and stderr are
captured together, in the order a terminal shows them. A non-zero exit code is shown as
``[exit N]``.

They also show files from ``examples/``, so that code in the docs is code that runs. The
whole block is generated from the file named in the marker, a path from the repository's
root::

    <!-- file: examples/showcase/editing/app/main.py -->
    ```python
    ...the file, generated...
    ```

Usage::

    uv run python scripts/update_showcase.py           # rewrite the documents
    uv run python scripts/update_showcase.py --check   # exit 1 if one is out of date

Runs are made reproducible with ``NO_COLOR=1`` and a fixed terminal width. The
environment's ``bin`` directory (where ``joinwright`` and ``ruff`` are installed) is put
first on ``PATH``.
"""

import argparse
import difflib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCUMENTS = (ROOT / "README.md", ROOT / "docs" / "showcase.md", ROOT / "docs" / "authoring.md")
EXAMPLES = ROOT / "examples"
WIDTH = 88
PROMPT = "$ "

_SESSION = re.compile(
    r"(?P<head>^<!-- session: (?P<project>[\w./-]+) -->\n```console\n)(?P<body>.*?)(?P<tail>^```$)",
    re.DOTALL | re.MULTILINE,
)
_FILE = re.compile(
    r"(?P<head>^<!-- file: (?P<path>[\w./-]+) -->\n```\w*\n)(?P<body>.*?)(?P<tail>^```$)",
    re.DOTALL | re.MULTILINE,
)
# What was meant as a marker: anything like one, and any comment directly above a code block.
_MARKER = re.compile(
    r"^[ \t]*<!--(?:[ \t]*(?:session|file):.*|.*-->[ \t]*(?=\n[ \t]*```))$", re.MULTILINE
)


@dataclass(frozen=True)
class Session:
    """One session in the document: a fixture project and the commands to run in it."""

    project: str
    commands: tuple[str, ...]


def parse_commands(body: str) -> tuple[str, ...]:
    """Return the commands (``$`` lines, without the prompt) of a session block."""
    return tuple(line.removeprefix(PROMPT) for line in body.splitlines() if line.startswith(PROMPT))


def environment(bin_dir: Path) -> dict[str, str]:
    """The environment commands run in: no color, a fixed width, unbuffered output."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("PYTHON", "JOINWRIGHT", "COLUMNS", "FORCE_COLOR"))
    }
    env.update(
        NO_COLOR="1",
        COLUMNS=str(WIDTH),
        PYTHONUNBUFFERED="1",
        PYTHONDONTWRITEBYTECODE="1",
        PATH=os.pathsep.join([str(bin_dir), env.get("PATH", "")]),
    )
    return env


def run_session(session: Session, *, fixtures: Path, env: dict[str, str]) -> str:
    """Run a session's commands in a fresh copy of its project; return the block body."""
    source = fixtures / session.project
    if not source.is_dir():
        raise SystemExit(f"error: no fixture project {session.project!r} in {fixtures}")
    with tempfile.TemporaryDirectory(prefix="joinwright-showcase-") as tmp:
        project = Path(tmp) / source.name
        shutil.copytree(source, project)
        lines: list[str] = []
        for command in session.commands:
            lines.append(PROMPT + command)
            completed = subprocess.run(
                command,
                shell=True,
                cwd=project,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                check=False,
            )
            output = completed.stdout.rstrip("\n")
            if tmp in output:
                raise SystemExit(
                    f"error: the output of {command!r} contains the temporary directory;"
                    " showcase output must not depend on where it runs"
                )
            if output:
                lines.extend(line.rstrip() for line in output.split("\n"))
            if completed.returncode != 0:
                lines.append(f"[exit {completed.returncode}]")
        return "".join(line + "\n" for line in lines)


def read_example(path: str, *, examples: Path) -> str:
    """Return the text of an example file, given its path from the repository's root."""
    file = (examples.parent / path).resolve()
    if not file.is_relative_to(examples.resolve()) or not file.is_file():
        raise SystemExit(f"error: no file {path!r} in {examples.name}/")
    text = file.read_text(encoding="utf-8")
    if not text.endswith("\n") or re.search(r"^```", text, re.MULTILINE):
        raise SystemExit(
            f"error: {path!r} can't be shown in a code block: it must end with a newline and"
            " have no line starting with ```"
        )
    return text


def update(text: str, *, examples: Path, env: dict[str, str]) -> str:
    """Return ``text`` with every example file and the output of every session regenerated."""
    blocks = {match.start() for pattern in (_SESSION, _FILE) for match in pattern.finditer(text)}
    for marker in _MARKER.finditer(text):
        # Without this, a typo in a marker would leave its block as it is, never checked.
        if marker.start() not in blocks:
            raise SystemExit(
                f"error: {marker[0]!r} isn't a marker with its code block; write"
                " '<!-- session: PROJECT -->' or '<!-- file: PATH -->' directly above the block"
            )

    def replace_file(match: re.Match[str]) -> str:
        return match["head"] + read_example(match["path"], examples=examples) + match["tail"]

    def replace_session(match: re.Match[str]) -> str:
        session = Session(match["project"], parse_commands(match["body"]))
        if not session.commands:
            raise SystemExit(f"error: session for {session.project!r} has no '$ ' commands")
        body = run_session(session, fixtures=examples / "showcase", env=env)
        return match["head"] + body + match["tail"]

    return _SESSION.sub(replace_session, _FILE.sub(replace_file, text))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if a document is out of date")
    args = parser.parse_args(argv)
    env = environment(Path(sys.executable).parent)
    stale = False
    for document in DOCUMENTS:
        current = document.read_text(encoding="utf-8")
        updated = update(current, examples=EXAMPLES, env=env)
        name = document.relative_to(ROOT).as_posix()
        if updated == current:
            print(f"{name} is {'up to date' if args.check else 'already up to date'}.")
        elif args.check:
            stale = True
            sys.stdout.writelines(
                difflib.unified_diff(
                    current.splitlines(keepends=True),
                    updated.splitlines(keepends=True),
                    f"{name} (committed)",
                    f"{name} (generated)",
                )
            )
            print(f"\n{name} is out of date. Run: uv run python scripts/update_showcase.py")
        else:
            document.write_text(updated, encoding="utf-8", newline="\n")
            print(f"Updated {name}.")
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
