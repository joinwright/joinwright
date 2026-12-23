"""Tests for formatting written files with configured commands (ADR-0011)."""

import sys
from pathlib import Path

import pytest

import joinwright
from joinwright import Plan, ops
from joinwright._formatting import TIMEOUT, CommandFormatter, load_formatter
from joinwright.errors import ConflictError, FormatError

PY = sys.executable


def script(code: str) -> tuple[str, ...]:
    """A command that runs ``code`` with this Python."""
    return (PY, "-c", code)


UPPER = script("import sys; sys.stdout.write(sys.stdin.read().upper())")


def _pyproject(project: Path, text: str) -> None:
    (project / "pyproject.toml").write_text(text, encoding="utf-8")


def _toml_list(command: tuple[str, ...]) -> str:
    return "[" + ", ".join(f"'{arg}'" for arg in command) + "]"


# --- load_formatter --------------------------------------------------------------------


def test_off_without_configuration(tmp_path: Path) -> None:
    assert load_formatter(tmp_path) is None
    _pyproject(tmp_path, '[project]\nname = "x"\n')
    assert load_formatter(tmp_path) is None
    _pyproject(tmp_path, "[tool.joinwright.format]\n")
    assert load_formatter(tmp_path) is None


def test_loads_patterns_in_order(tmp_path: Path) -> None:
    _pyproject(tmp_path, '[tool.joinwright.format]\n"*.py" = ["a", "-"]\n"*.md" = ["b"]\n')
    assert load_formatter(tmp_path) == CommandFormatter(
        tmp_path, (("*.py", ("a", "-")), ("*.md", ("b",)))
    )


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[tool.joinwright\n", r"^can't read pyproject.toml: "),
        ('[tool.joinwright]\nformat = "ruff"\n', r"must be a table of pattern = command$"),
        ('[tool.joinwright.format]\n"*.py" = "ruff"\n', r"the command for '\*\.py' must be"),
        ('[tool.joinwright.format]\n"*.py" = []\n', r"must be a non-empty list of strings"),
        ('[tool.joinwright.format]\n"*.py" = ["ruff", 1]\n', r"must be a non-empty list"),
    ],
)
def test_malformed_configuration(tmp_path: Path, text: str, message: str) -> None:
    _pyproject(tmp_path, text)
    with pytest.raises(FormatError, match=message):
        load_formatter(tmp_path)


def test_unreadable_pyproject_says_what_to_do(tmp_path: Path) -> None:
    _pyproject(tmp_path, "x =\n")
    with pytest.raises(FormatError) as exc_info:
        load_formatter(tmp_path)
    assert exc_info.value.hint == "Fix it and run again, or run with --no-format."


def test_pyproject_that_isnt_utf8(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_bytes(b"name = '\xff'\n")
    with pytest.raises(FormatError, match=r"^can't read pyproject.toml: "):
        load_formatter(tmp_path)


# --- CommandFormatter ------------------------------------------------------------------


def test_formats_matching_files(tmp_path: Path) -> None:
    formatter = CommandFormatter(tmp_path, (("*.txt", UPPER),))
    assert formatter("notes/a.txt", "hello\n") == "HELLO\n"
    assert formatter("a.py", "hello\n") == "hello\n"


def test_first_matching_pattern_wins(tmp_path: Path) -> None:
    first = script("import sys; sys.stdout.write('first')")
    formatter = CommandFormatter(tmp_path, (("*.txt", first), ("*", UPPER)))
    assert formatter("a.txt", "x") == "first"
    assert formatter("a.md", "x") == "X"


def test_path_placeholder_and_working_directory(tmp_path: Path) -> None:
    show = script("import os, sys; sys.stdout.write(sys.argv[1] + ' in ' + os.getcwd())")
    formatter = CommandFormatter(tmp_path, (("*", (*show, "{path}")),))
    assert formatter("app/main.py", "") == f"app/main.py in {tmp_path.resolve()}"


def test_text_is_utf8(tmp_path: Path) -> None:
    echo = script("import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())")
    assert CommandFormatter(tmp_path, (("*", echo),))("a", "café ✓\n") == "café ✓\n"


def test_missing_command(tmp_path: Path) -> None:
    formatter = CommandFormatter(tmp_path, (("*", ("joinwright-no-such-formatter", "-")),))
    with pytest.raises(
        FormatError,
        match=r"^can't run the formatter for 'a\.py', `joinwright-no-such-formatter -`: ",
    ) as exc:
        formatter("a.py", "")
    assert exc.value.hint is not None
    assert "--no-format" in exc.value.hint


def test_failing_command(tmp_path: Path) -> None:
    fail = script("import sys; sys.stderr.write('bad syntax\\n'); sys.exit(2)")
    with pytest.raises(FormatError, match=r"exited with code 2: bad syntax$") as exc:
        CommandFormatter(tmp_path, (("*", fail),))("a.py", "")
    assert str(exc.value).startswith("the formatter for 'a.py', `")
    quiet = script("raise SystemExit(1)")
    with pytest.raises(FormatError, match=r"exited with code 1$"):
        CommandFormatter(tmp_path, (("*", quiet),))("a.py", "")


def test_hanging_command_times_out(tmp_path: Path) -> None:
    hang = script("import time; time.sleep(30)")
    formatter = CommandFormatter(tmp_path, (("*", hang),), timeout=0.2)
    with pytest.raises(FormatError, match=r"didn't finish within 0\.2 seconds$") as exc:
        formatter("a.py", "")
    assert exc.value.hint is not None


def test_default_timeout_is_generous(tmp_path: Path) -> None:
    assert CommandFormatter(tmp_path, ()).timeout == TIMEOUT >= 60


def test_output_that_isnt_utf8(tmp_path: Path) -> None:
    latin = script("import sys; sys.stdout.buffer.write(b'caf\\xe9')")
    with pytest.raises(FormatError, match=r"wrote output that isn't UTF-8$"):
        CommandFormatter(tmp_path, (("*", latin),))("a.txt", "")


# --- in the engine and joinwright.run --------------------------------------------------


def test_execute_compares_formatted_text(tmp_path: Path) -> None:
    formatter = CommandFormatter(tmp_path, (("*.txt", UPPER),))
    plan = Plan([ops.CreateFile("a.txt", "hello\r\n")])
    first = joinwright.execute(plan, tmp_path, dry_run=False, formatter=formatter)
    assert first.diff == "--- /dev/null\n+++ b/a.txt\n@@ -0,0 +1 @@\n+HELLO\n"
    assert (tmp_path / "a.txt").read_text() == "HELLO\n"
    rerun = joinwright.execute(plan, tmp_path, dry_run=False, formatter=formatter)
    assert not rerun.has_changes
    # Without the formatter, the generated text differs from the file: a conflict.
    with pytest.raises(ConflictError):
        joinwright.execute(plan, tmp_path, dry_run=True)


def test_run_uses_the_projects_configuration(tmp_path: Path) -> None:
    _pyproject(tmp_path, f'[tool.joinwright.format]\n"LICENSE" = {_toml_list(UPPER)}\n')
    options = {"holder": "Ada", "year": 2026}
    plain = joinwright.run(
        "license", project=tmp_path, options=options, dry_run=True, formatting=False
    )
    assert "+MIT License\n" in plain.diff
    formatted = joinwright.run("license", project=tmp_path, options=options, dry_run=True)
    assert "+MIT LICENSE\n" in formatted.diff


def test_run_without_local_code_skips_the_formatter(tmp_path: Path) -> None:
    # local=False runs none of the project's code, its formatter commands included.
    _pyproject(tmp_path, f'[tool.joinwright.format]\n"LICENSE" = {_toml_list(UPPER)}\n')
    options = {"holder": "Ada", "year": 2026}
    result = joinwright.run("license", project=tmp_path, options=options, dry_run=True, local=False)
    assert "+MIT License\n" in result.diff
