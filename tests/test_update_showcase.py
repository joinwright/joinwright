"""Tests for scripts/update_showcase.py, which regenerates docs/showcase.md and
docs/authoring.md.

CI runs the script with ``--check`` against the real documents; these tests cover how it
parses sessions, runs commands, fills in files and reports a stale document, using a
throwaway fixture.
"""

import importlib.util
import runpy
import sys
import types
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "update_showcase.py"


@pytest.fixture(scope="module")
def script() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("update_showcase", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def examples(tmp_path: Path) -> Path:
    project = tmp_path / "examples" / "showcase" / "demo"
    project.mkdir(parents=True)
    (project / "greeting.txt").write_text("hello\n")
    return tmp_path / "examples"


def _env(script: types.ModuleType) -> dict[str, str]:
    return script.environment(Path(sys.executable).parent)  # type: ignore[no-any-return]


DOCUMENT = """# Demo

<!-- session: demo -->
```console
$ cat greeting.txt
stale output
$ echo changed > greeting.txt && cat greeting.txt
$ true
$ echo oops >&2; exit 3
```

Text between sessions is kept.

<!-- session: demo -->
```console
$ cat greeting.txt
```

```console
$ not a session, no marker
```
"""

EXPECTED = """# Demo

<!-- session: demo -->
```console
$ cat greeting.txt
hello
$ echo changed > greeting.txt && cat greeting.txt
changed
$ true
$ echo oops >&2; exit 3
oops
[exit 3]
```

Text between sessions is kept.

<!-- session: demo -->
```console
$ cat greeting.txt
hello
```

```console
$ not a session, no marker
```
"""


def test_parse_commands(script: types.ModuleType) -> None:
    body = "$ joinwright list\nNAME  ...\n$ echo 'a $ b'\n  $ indented is output\n"
    assert script.parse_commands(body) == ("joinwright list", "echo 'a $ b'")


@pytest.mark.skipif(sys.platform == "win32", reason="sessions run in a POSIX shell")
def test_update_regenerates_each_session_in_a_fresh_copy(
    script: types.ModuleType, examples: Path
) -> None:
    assert script.update(DOCUMENT, examples=examples, env=_env(script)) == EXPECTED
    # The fixture itself is never changed.
    assert (examples / "showcase" / "demo" / "greeting.txt").read_text() == "hello\n"


def test_environment_is_reproducible(
    script: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "200")
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setenv("JOINWRIGHT_UPDATE_SNAPSHOTS", "1")
    env = script.environment(Path("/venv/bin"))
    assert env["NO_COLOR"] == "1"
    assert env["COLUMNS"] == str(script.WIDTH)
    assert "FORCE_COLOR" not in env
    assert "JOINWRIGHT_UPDATE_SNAPSHOTS" not in env
    assert env["PATH"].startswith(str(Path("/venv/bin")))


@pytest.mark.skipif(sys.platform == "win32", reason="sessions run in a POSIX shell")
def test_output_must_not_depend_on_the_temporary_directory(
    script: types.ModuleType, examples: Path
) -> None:
    document = "<!-- session: demo -->\n```console\n$ pwd\n```\n"
    with pytest.raises(SystemExit, match=r"contains the temporary directory"):
        script.update(document, examples=examples, env=_env(script))


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ("<!-- session: missing -->\n```console\n$ true\n```\n", r"no fixture project"),
        ("<!-- session: demo -->\n```console\njust output\n```\n", r"has no '\$ ' commands"),
        ("<!-- session: demo -->\n\n```console\n$ true\n```\n", r"isn't a marker with"),
        ("<!-- file: examples/showcase/demo/greeting.txt -->\ntext\n", r"isn't a marker with"),
        ("<!-- flie: examples/a.py -->\n```python\n```\n", r"isn't a marker with"),
        ("<!-- File: examples/a.py -->\n```python\n```\n", r"isn't a marker with"),
        ("<!--file: examples/a.py -->\n```python\n```\n", r"isn't a marker with"),
        ("  <!-- session: demo -->\n```console\n$ true\n```\n", r"isn't a marker with"),
        ("<!-- file: examples/missing.txt -->\n```\n```\n", r"no file 'examples/missing.txt'"),
        ("<!-- file: examples/../secret.txt -->\n```\n```\n", r"no file 'examples/../secret.txt'"),
    ],
)
def test_malformed_blocks(
    script: types.ModuleType, examples: Path, document: str, message: str
) -> None:
    (examples.parent / "secret.txt").write_text("not an example\n")
    with pytest.raises(SystemExit, match=message):
        script.update(document, examples=examples, env=_env(script))


def test_update_fills_in_files(script: types.ModuleType, examples: Path) -> None:
    (examples / "code.py").write_text('BACKSLASH = "\\\\1"\n')
    document = (
        "<!-- file: examples/code.py -->\n```python\nstale\n```\n\nText.\n\n"
        "<!-- file: examples/showcase/demo/greeting.txt -->\n```\n```\n"
    )
    assert script.update(document, examples=examples, env={}) == (
        '<!-- file: examples/code.py -->\n```python\nBACKSLASH = "\\\\1"\n```\n\nText.\n\n'
        "<!-- file: examples/showcase/demo/greeting.txt -->\n```\nhello\n```\n"
    )


@pytest.mark.parametrize("text", ["no newline at the end", "text\n```\nmore\n"])
def test_files_that_would_break_the_block(
    script: types.ModuleType, examples: Path, text: str
) -> None:
    (examples / "odd.md").write_text(text)
    with pytest.raises(SystemExit, match=r"can't be shown in a code block"):
        script.update("<!-- file: examples/odd.md -->\n```\n```\n", examples=examples, env={})


@pytest.mark.skipif(sys.platform == "win32", reason="sessions run in a POSIX shell")
def test_main_writes_and_checks(
    script: types.ModuleType,
    examples: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    document = tmp_path / "docs" / "showcase.md"
    document.parent.mkdir()
    document.write_text(DOCUMENT)
    other = document.with_name("authoring.md")
    other.write_text("Nothing generated here.\n")
    monkeypatch.setattr(script, "ROOT", tmp_path)
    monkeypatch.setattr(script, "DOCUMENTS", (document, other))
    monkeypatch.setattr(script, "EXAMPLES", examples)

    assert script.main(["--check"]) == 1
    out = capsys.readouterr().out
    assert "-stale output\n+hello\n" in out
    assert out.endswith(
        "docs/showcase.md is out of date. Run: uv run python scripts/update_showcase.py\n"
        "docs/authoring.md is up to date.\n"  # every document is checked, not just the first
    )
    assert document.read_text() == DOCUMENT  # --check never writes

    assert script.main([]) == 0
    assert capsys.readouterr().out == (
        "Updated docs/showcase.md.\ndocs/authoring.md is already up to date.\n"
    )
    assert document.read_text() == EXPECTED

    assert script.main([]) == 0
    assert capsys.readouterr().out == (
        "docs/showcase.md is already up to date.\ndocs/authoring.md is already up to date.\n"
    )
    assert script.main(["--check"]) == 0
    assert capsys.readouterr().out == (
        "docs/showcase.md is up to date.\ndocs/authoring.md is up to date.\n"
    )


def test_runs_as_a_script(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--help"])
    with pytest.raises(SystemExit) as exc_info:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert exc_info.value.code == 0
    assert "--check" in capsys.readouterr().out
