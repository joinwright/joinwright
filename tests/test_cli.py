"""Tests for the ``joinwright`` command line.

The sessions follow the CLI mockups agreed in PR #5 (ADR-0010), now replaced by
docs/showcase.md, which is generated from real runs.
"""

import json
import shutil
import subprocess
import sys
import sysconfig
import textwrap
from pathlib import Path

import click
import pytest
from click.testing import CliRunner, Result

from joinwright import __version__
from joinwright.cli import _color_diff, _prescan, _print_result, _table, cli, main, run_command
from joinwright.engine import Kept
from joinwright.engine import Result as RunResult
from joinwright.workspace import FileChange
from tests.conftest import InstallPackage, write_local

MIT = ["--holder", "Ada Lovelace", "--year", "2026"]

ECHO = '''
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from joinwright import Context, generator, ops


class Mode(Enum):
    FAST = "fast"
    SLOW = "slow"


@dataclass
class Options:
    name: str = field(metadata={"help": "The name."})
    count: int = 1
    ratio: float = 0.5
    loud: bool = False
    out: Path = Path("out.txt")
    mode: Mode = Mode.FAST
    tags: list[str] = field(default_factory=list)
    note: str | None = None


@generator("echo", options=Options)
def echo(opts: Options, ctx: Context) -> list[ops.CreateFile]:
    """Write the options to a file."""
    text = (
        f"name={opts.name!r} count={opts.count!r} ratio={opts.ratio!r} loud={opts.loud!r}"
        f" out={opts.out.as_posix()!r}:{type(opts.out).__name__ != 'str'} mode={opts.mode}"
        f" tags={opts.tags!r} note={opts.note!r}\\n"
    )
    return [ops.CreateFile(opts.out.as_posix(), text)]
'''

FAILING = """
from joinwright import generator, ops


@generator("changelog")
def changelog(opts, ctx):
    \"\"\"Add a CHANGELOG.md.\"\"\"
    data = {}
    return [ops.CreateFile("CHANGELOG.md", data["version"])]
"""

LOCAL_LICENSE = """
from joinwright import generator, ops


@generator("license")
def license_header(opts, ctx):
    \"\"\"Our company license header.\"\"\"
    return [ops.CreateFile("LICENSE", "Proprietary.\\n")]
"""


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty project directory, which is also the current directory."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("COLUMNS", "100")
    return tmp_path


def invoke(*args: str, **kwargs: object) -> Result:
    return CliRunner().invoke(cli, list(args), **kwargs)  # type: ignore[arg-type]


# --- top level -------------------------------------------------------------------------


def test_no_arguments_prints_help(project: Path) -> None:
    result = invoke()
    assert result.exit_code == 0
    assert result.stdout.startswith("Usage: joinwright [OPTIONS] [COMMAND] [ARGS]...\n")
    assert "Write code generators with safe, syntax-aware edits." in result.stdout
    assert "  list           List available generators.\n" in result.stdout
    assert (
        "  new-generator  Create a generator in this project, with a template and" in result.stdout
    )
    assert "  run            Run a generator.\n" in result.stdout
    assert "  show           Show a generator's description and options.\n" in result.stdout
    assert (
        "  status         Show what joinwright generated and what changed by hand" in result.stdout
    )


def test_version(project: Path) -> None:
    result = invoke("--version")
    assert (result.exit_code, result.stdout) == (0, f"joinwright {__version__}\n")


def test_unknown_command_is_a_usage_error(project: Path) -> None:
    result = invoke("lst")
    assert result.exit_code == 2
    assert "No such command 'lst'" in result.stderr


def test_main_returns_the_exit_code(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert main(["--version"]) == 0
    assert main(["run", "licence"]) == 2
    (project / "LICENSE").write_text("All rights reserved.\n")
    assert main(["run", "license", *MIT]) == 3
    assert (
        "Move or delete LICENSE and run again, or run with --overwrite" in capsys.readouterr().err
    )


def test_console_script_is_installed() -> None:
    # Runs the installed `joinwright` script from the environment, as a user would.
    script = shutil.which("joinwright", path=sysconfig.get_path("scripts"))
    assert script is not None, "the joinwright console script is not installed"
    result = subprocess.run([script, "--version"], capture_output=True, text=True, check=False)
    assert result.returncode == 0
    assert result.stdout == f"joinwright {__version__}\n"


# --- list ------------------------------------------------------------------------------


def test_list_builtins_only(project: Path) -> None:
    result = invoke("list")
    assert result.exit_code == 0
    assert result.stdout == (
        "NAME      DESCRIPTION           SOURCE\nlicense   Add a LICENSE file.   built-in\n"
    )
    assert result.stderr == ""


def test_list_all_sources(project: Path, install_package: InstallPackage) -> None:
    install_package(
        "joinwright-fastapi",
        "0.3.0",
        files={
            "jw_fastapi.py": """
                from joinwright import generator

                @generator("router")
                def router(opts, ctx):
                    \"\"\"Add a FastAPI router and register it.\"\"\"
                    return []
            """
        },
        entry_points={"router": "jw_fastapi:router"},
    )
    write_local(project, "docs.py", FAILING)
    result = invoke("list")
    assert result.exit_code == 0
    assert result.stdout == textwrap.dedent("""\
        NAME        DESCRIPTION                             SOURCE
        changelog   Add a CHANGELOG.md.                     project: .joinwright/generators/docs.py
        license     Add a LICENSE file.                     built-in
        router      Add a FastAPI router and register it.   joinwright-fastapi 0.3.0
        """)


def test_list_warns_about_every_problem_first(
    project: Path, install_package: InstallPackage
) -> None:
    install_package(
        "joinwright-broken",
        "0.1.0",
        files={"jw_broken.py": "import no_such_module_for_joinwright\n"},
        entry_points={"yaml-config": "jw_broken:gen"},
    )
    write_local(project, "license.py", LICENSE_LOCAL_SOURCE)
    result = invoke("list")
    assert result.exit_code == 0
    assert result.stderr == (
        "Warning: generator 'license' from .joinwright/generators/license.py replaces the"
        " built-in one.\n"
        "Warning: skipping generator 'yaml-config' from joinwright-broken 0.1.0:"
        " ModuleNotFoundError: No module named 'no_such_module_for_joinwright'.\n"
    )
    assert "license   Our company license header.   project: .joinwright/" in result.stdout


def test_list_with_no_local(project: Path) -> None:
    write_local(project, "license.py", LICENSE_LOCAL_SOURCE)
    result = invoke("list", "--no-local")
    assert "built-in" in result.stdout
    assert result.stderr == ""


def test_list_with_project(project: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    other = tmp_path_factory.mktemp("other")
    write_local(other, "docs.py", FAILING)
    assert "changelog" in invoke("list", "--project", str(other)).stdout
    assert "changelog" not in invoke("list").stdout


def test_table_truncates_descriptions_to_the_width() -> None:
    rows = [("changelog", "Add a CHANGELOG.md in Keep a Changelog format.", "built-in")]
    assert _table(rows, width=60).splitlines() == [
        "NAME        DESCRIPTION                             SOURCE",
        "changelog   Add a CHANGELOG.md in Keep a Changel…   built-in",
    ]
    # The description column never gets narrower than its header.
    narrow = _table(rows, width=10).splitlines()
    assert narrow[1] == "changelog   Add a CHAN…   built-in"


# --- show ------------------------------------------------------------------------------


def test_show(project: Path) -> None:
    result = invoke("show", "license")
    assert result.exit_code == 0
    assert result.stdout == textwrap.dedent("""\
        license: Add a LICENSE file.
        Source: built-in (joinwright.builtins.license)

        Usage: joinwright run license [OPTIONS]

        Options:
          --kind [mit|apache-2.0]  License to add.  [default: mit]
          --holder TEXT            Copyright holder; mit only.
          --year INTEGER           Copyright year; mit only.
        """)


def test_show_options_match_run_help(project: Path) -> None:
    shown = invoke("show", "license").stdout.split("Options:\n")[1]
    help_text = invoke("run", "license", "--help").stdout
    assert shown in help_text
    for flag in ["--dry-run", "--project", "--no-local", "--no-format", "--debug", "--help"]:
        assert flag in help_text
        assert flag not in shown


def test_show_a_project_generator_with_a_clash(project: Path) -> None:
    write_local(project, "license.py", LICENSE_LOCAL_SOURCE)
    result = invoke("show", "license")
    assert result.stderr == (
        "Warning: generator 'license' from .joinwright/generators/license.py replaces the"
        " built-in one.\n"
    )
    assert result.stdout.startswith(
        "license: Our company license header.\nSource: project (.joinwright/generators/license.py)"
        "\n\nUsage: joinwright run license [OPTIONS]\n"
    )


def test_show_a_package_generator(project: Path, install_package: InstallPackage) -> None:
    install_package(
        "joinwright-fastapi",
        "0.3.0",
        files={
            "jw_fastapi/__init__.py": "",
            "jw_fastapi/router.py": """
                from joinwright import generator

                @generator("router", description="")
                def router(opts, ctx):
                    return []
            """,
        },
        entry_points={"router": "jw_fastapi.router:router"},
    )
    result = invoke("show", "router")
    assert result.stdout.startswith(
        "router\nSource: joinwright-fastapi 0.3.0 (jw_fastapi.router)\n"
    )


def test_show_unknown_generator(project: Path) -> None:
    result = invoke("show", "licence")
    assert result.exit_code == 2
    assert result.stderr == (
        "Error: No generator named 'licence'. Did you mean 'license'?\n"
        "Run 'joinwright list' to see all generators.\n"
    )


def test_show_a_broken_package_has_no_debug_hint(
    project: Path, install_package: InstallPackage
) -> None:
    install_package(
        "joinwright-broken",
        "0.1.0",
        files={"jw_broken.py": "raise RuntimeError('boom')\n"},
        entry_points={"broken": "jw_broken:gen"},
    )
    result = invoke("show", "broken")
    assert result.exit_code == 1
    assert result.stderr.endswith(
        "Error: Generator 'broken' from joinwright-broken 0.1.0 could not be loaded:"
        " RuntimeError: boom\n"
    )
    assert "--debug" not in result.stderr


# --- run: sessions from the mockups ----------------------------------------------------


def test_dry_run(project: Path) -> None:
    result = invoke("run", "license", *MIT, "--dry-run")
    assert result.exit_code == 0
    assert result.stdout.startswith(
        "--- /dev/null\n+++ b/LICENSE\n@@ -0,0 +1,21 @@\n+MIT License\n+\n"
        "+Copyright (c) 2026 Ada Lovelace\n"
    )
    assert result.stdout.endswith("+SOFTWARE.\n")
    assert result.stderr == "\nDry run: would create 1 file (LICENSE). Nothing was written.\n"
    assert not (project / "LICENSE").exists()


def test_real_run_then_rerun(project: Path) -> None:
    result = invoke("run", "license", *MIT)
    assert result.exit_code == 0
    assert result.stdout == "created  LICENSE\n"
    assert result.stderr == "\nCreated 1 file. Updated .joinwright/manifest.toml.\n"
    assert (project / "LICENSE").read_text().startswith("MIT License\n")

    rerun = invoke("run", "license", *MIT)
    assert rerun.exit_code == 0
    assert rerun.stdout == ""
    assert rerun.stderr == "Nothing to change; the project is already up to date.\n"


def test_run_in_another_project(project: Path) -> None:
    (project / "sub").mkdir()
    result = invoke("run", "license", *MIT, "--project", "sub")
    assert result.stdout == "created  LICENSE\n"
    assert result.stderr == "\nCreated 1 file in sub. Updated .joinwright/manifest.toml.\n"
    assert (project / "sub" / "LICENSE").exists()


def test_run_with_a_missing_project_is_a_usage_error(project: Path) -> None:
    result = invoke("run", "license", *MIT, "--project=missing")
    assert result.exit_code == 2
    assert "Invalid value for '--project': Directory 'missing' does not exist." in result.stderr


def test_conflict(project: Path) -> None:
    (project / "LICENSE").write_text("All rights reserved.\n")
    result = invoke("run", "license", *MIT)
    assert result.exit_code == 3
    assert result.stdout == ""
    assert result.stderr == (
        "Error: Render 'LICENSE': the file already exists with different content, and"
        " joinwright won't overwrite it.\n"
        "Move or delete LICENSE and run again, or run with --overwrite to replace it.\n"
    )
    assert (project / "LICENSE").read_text() == "All rights reserved.\n"


def test_invalid_options_from_the_generator_are_a_usage_error(project: Path) -> None:
    result = invoke("run", "license", "--year", "2026")
    assert result.exit_code == 2
    assert result.stderr == (
        "Usage: joinwright run license [OPTIONS]\n"
        "Try 'joinwright run license --help' for help.\n\n"
        "Error: Invalid options for generator 'license': --holder and --year are required"
        " for --kind mit.\n"
    )


def test_invalid_value_is_a_usage_error(project: Path) -> None:
    result = invoke("run", "license", "--holder", "Ada", "--year", "next")
    assert result.exit_code == 2
    assert result.stderr.endswith(
        "\nError: Invalid value for '--year': 'next' is not a valid integer.\n"
    )


def test_unknown_generator(project: Path) -> None:
    result = invoke("run", "licence")
    assert result.exit_code == 2
    assert result.stderr == (
        "Error: No generator named 'licence'. Did you mean 'license'?\n"
        "Run 'joinwright list' to see all generators.\n"
    )


def test_generator_failure_shows_the_location(project: Path) -> None:
    path = write_local(project, "docs.py", FAILING)
    line = (
        path.read_text()
        .splitlines()
        .index('    return [ops.CreateFile("CHANGELOG.md", data["version"])]')
        + 1
    )
    result = invoke("run", "changelog")
    assert result.exit_code == 1
    assert result.stderr == (
        "Error: Generator 'changelog' failed: KeyError: 'version'\n"
        f"  in .joinwright/generators/docs.py, line {line}, in changelog\n"
        "(Run with --debug to see the full traceback.)\n"
    )


def test_debug_prints_the_traceback(project: Path) -> None:
    write_local(project, "docs.py", FAILING)
    result = invoke("run", "changelog", "--debug")
    assert result.exit_code == 1
    assert result.stderr.startswith("Traceback (most recent call last):\n")
    assert "KeyError: 'version'" in result.stderr
    assert "joinwright.errors.GeneratorFailedError: generator 'changelog' failed" in result.stderr
    assert result.stderr.endswith("\nError: Generator 'changelog' failed: KeyError: 'version'\n")


def test_template_error(project: Path) -> None:
    write_local(
        project,
        "docs.py",
        """
        from joinwright import generator, ops

        @generator("changelog")
        def changelog(opts, ctx):
            return [ops.Render("changelog.md.j2", "CHANGELOG.md", version="1.0")]
        """,
    )
    templates = project / ".joinwright" / "generators" / "templates"
    templates.mkdir()
    (templates / "changelog.md.j2").write_text("# {{ project_name }}\n")
    result = invoke("run", "changelog")
    assert result.exit_code == 1
    assert result.stderr == (
        "Error: Render 'CHANGELOG.md': template 'changelog.md.j2': 'project_name' is"
        " undefined. Variables provided: version\n"
        "(Run with --debug to see the full traceback.)\n"
    )


def test_run_warns_which_generator_it_uses(project: Path) -> None:
    write_local(project, "license.py", LICENSE_LOCAL_SOURCE)
    write_local(project, "docs.py", FAILING.replace('data["version"]', '"# Changelog\\n"'))
    result = invoke("run", "license")
    assert result.exit_code == 0
    assert result.stderr == (
        "Warning: running 'license' from .joinwright/generators/license.py, which replaces"
        " the built-in one.\n\nCreated 1 file. Updated .joinwright/manifest.toml.\n"
    )
    assert (project / "LICENSE").read_text() == "Proprietary.\n"

    other = invoke("run", "changelog")
    assert other.stderr == "\nCreated 1 file. Updated .joinwright/manifest.toml.\n"


def test_no_local_runs_the_builtin(project: Path) -> None:
    write_local(project, "license.py", LICENSE_LOCAL_SOURCE)
    result = invoke("run", "license", *MIT, "--no-local")
    assert result.exit_code == 0
    assert result.stderr == "\nCreated 1 file. Updated .joinwright/manifest.toml.\n"
    assert (project / "LICENSE").read_text().startswith("MIT License")


def test_broken_package_on_run(project: Path, install_package: InstallPackage) -> None:
    install_package(
        "joinwright-broken",
        "0.1.0",
        files={"jw_broken.py": "raise RuntimeError('boom')\n"},
        entry_points={"broken": "jw_broken:gen"},
    )
    result = invoke("run", "broken")
    assert result.exit_code == 1
    assert result.stderr == (
        "Error: Generator 'broken' from joinwright-broken 0.1.0 could not be loaded:"
        " RuntimeError: boom\n"
        "(Run with --debug to see the full traceback.)\n"
    )


def test_run_help_lists_generators(project: Path) -> None:
    result = invoke("run", "--help")
    assert result.exit_code == 0
    assert "Usage: joinwright run [OPTIONS] GENERATOR [OPTIONS]..." in result.stdout
    assert "Generators:\n  license  Add a LICENSE file.\n" in result.stdout
    assert invoke("run").exit_code == 2


def test_run_group_finds_commands_by_name(project: Path) -> None:
    with click.Context(run_command) as ctx:
        assert run_command.list_commands(ctx) == ["license"]
        command = run_command.get_command(ctx, "license")
        assert command is not None
        assert command.name == "license"
        assert run_command.get_command(ctx, "licence") is None


# --- options as flags ------------------------------------------------------------------


def test_option_types_map_to_flags(project: Path) -> None:
    write_local(project, "echo.py", ECHO)
    result = invoke(
        "run",
        "echo",
        "--name",
        "x",
        "--count",
        "3",
        "--ratio",
        "1.5",
        "--loud",
        "--out",
        "sub/o.txt",
        "--mode",
        "slow",
        "--tags",
        "a",
        "--tags",
        "b",
        "--note",
        "n",
    )
    assert result.exit_code == 0, result.stderr
    assert (project / "sub" / "o.txt").read_text() == (
        "name='x' count=3 ratio=1.5 loud=True out='sub/o.txt':True mode=Mode.SLOW"
        " tags=['a', 'b'] note='n'\n"
    )


def test_defaults_come_from_the_dataclass(project: Path) -> None:
    write_local(project, "echo.py", ECHO)
    result = invoke("run", "echo", "--name", "x", "--no-loud")
    assert result.exit_code == 0, result.stderr
    assert (project / "out.txt").read_text() == (
        "name='x' count=1 ratio=0.5 loud=False out='out.txt':True mode=Mode.FAST"
        " tags=[] note=None\n"
    )


def test_required_options_are_required(project: Path) -> None:
    write_local(project, "echo.py", ECHO)
    result = invoke("run", "echo")
    assert result.exit_code == 2
    assert result.stderr.endswith("\nError: Missing option '--name'.\n")


def test_option_help(project: Path) -> None:
    write_local(project, "echo.py", ECHO)
    help_text = invoke("show", "echo").stdout
    assert "--name TEXT" in help_text
    assert "The name.  [required]" in help_text
    assert "--count INTEGER" in help_text
    assert "[default: 1]" in help_text
    assert "--ratio FLOAT" in help_text
    assert "--loud / --no-loud" in help_text
    assert "--out PATH" in help_text
    assert "[default: out.txt]" in help_text
    assert "--mode [fast|slow]" in help_text
    assert "[default: fast]" in help_text
    assert "--tags TEXT" in help_text
    assert "--note TEXT" in help_text


def test_prescan_finds_runs_own_flags() -> None:
    assert _prescan([]) == _prescan(["--project"])
    settings = _prescan(["--holder", "x", "--project", "p", "--no-local", "--debug"])
    assert (settings.project, settings.local, settings.debug) == ("p", False, True)
    assert _prescan(["--project=q"]).project == "q"
    assert _prescan(["--", "--debug"]).debug is False


# --- output ----------------------------------------------------------------------------


def test_modified_files_are_reported(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # No Phase 2 operation modifies a file yet; Phase 3's edits do.
    changes = (
        FileChange("a.py", None, "a\n"),
        FileChange("b.py", "b\n", "B\n"),
        FileChange("c.py", "c\n", "C\n"),
    )
    _print_result(RunResult(changes, "", dry_run=False), project=Path("."))
    out, err = capsys.readouterr()
    assert out == "created  a.py\nmodified b.py\nmodified c.py\n"
    assert err == "\nCreated 1 file and modified 2 files.\n"

    many = tuple(FileChange(f"{name}.py", "x\n", "y\n") for name in "abcd")
    _print_result(RunResult(many, "diff\n", dry_run=True), project=Path("."))
    out, err = capsys.readouterr()
    assert out == "diff\n"
    assert err == "\nDry run: would modify 4 files. Nothing was written.\n"


def test_color_on_a_terminal(project: Path) -> None:
    result = invoke("run", "license", *MIT, "--dry-run", color=True)
    assert result.stdout.startswith(
        "\x1b[1m--- /dev/null\x1b[0m\n\x1b[1m+++ b/LICENSE\x1b[0m\n"
        "\x1b[36m@@ -0,0 +1,21 @@\x1b[0m\n\x1b[32m+MIT License\x1b[0m\n"
    )
    real = invoke("run", "license", *MIT, color=True)
    assert real.stdout == "\x1b[32mcreated  \x1b[0mLICENSE\n"


def test_no_color_turns_color_off(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    write_local(project, "license.py", LICENSE_LOCAL_SOURCE)
    result = invoke("run", "license", "--dry-run", color=True)
    assert "\x1b[" not in result.stdout + result.stderr
    assert result.stderr.startswith("Warning: running")


def test_warning_is_yellow(project: Path) -> None:
    write_local(project, "license.py", LICENSE_LOCAL_SOURCE)
    result = invoke("list", color=True)
    assert result.stderr.startswith("\x1b[33mWarning:\x1b[0m generator 'license'")


def test_color_diff_tells_removed_lines_from_headers() -> None:
    diff = (
        "--- a/x\n+++ b/x\n@@ -1,3 +1,3 @@\n--- removed\n+++ added\n \x0ckept\n"
        " same\n\\ No newline at end of file\n@@ -9 +9 @@\n-z\n\\ No newline at end of file\n+z\n"
        "--- /dev/null\n+++ b/y\n@@ -0,0 +1 @@\n+y\n"
    )
    bold, red, green = ("\x1b[1m", "\x1b[31m", "\x1b[32m")
    cyan, reset = "\x1b[36m", "\x1b[0m"
    assert _color_diff(diff).split("\n") == [
        f"{bold}--- a/x{reset}",
        f"{bold}+++ b/x{reset}",
        f"{cyan}@@ -1,3 +1,3 @@{reset}",
        f"{red}--- removed{reset}",
        f"{green}+++ added{reset}",
        " \x0ckept",
        " same",
        "\\ No newline at end of file",
        f"{cyan}@@ -9 +9 @@{reset}",
        f"{red}-z{reset}",
        "\\ No newline at end of file",
        f"{green}+z{reset}",
        f"{bold}--- /dev/null{reset}",
        f"{bold}+++ b/y{reset}",
        f"{cyan}@@ -0,0 +1 @@{reset}",
        f"{green}+y{reset}",
        "",
    ]


# --- formatting ------------------------------------------------------------------------


def _configure_formatter(project: Path) -> None:
    command = [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read().upper())"]
    quoted = ", ".join(f"'{arg}'" for arg in command)
    (project / "pyproject.toml").write_text(
        f'[tool.joinwright.format]\n"LICENSE" = [{quoted}]\n', encoding="utf-8"
    )


def test_run_formats_with_the_configured_command(project: Path) -> None:
    _configure_formatter(project)
    result = invoke("run", "license", *MIT)
    assert result.exit_code == 0, result.stderr
    assert (project / "LICENSE").read_text().startswith("MIT LICENSE\n\nCOPYRIGHT (C) 2026")
    # Re-running compares formatted output with the file, so it stays idempotent.
    assert invoke("run", "license", *MIT).stderr == (
        "Nothing to change; the project is already up to date.\n"
    )


def test_no_format(project: Path) -> None:
    _configure_formatter(project)
    result = invoke("run", "license", *MIT, "--no-format")
    assert result.exit_code == 0
    assert (project / "LICENSE").read_text().startswith("MIT License\n")


def test_formatter_failure(project: Path) -> None:
    (project / "pyproject.toml").write_text(
        '[tool.joinwright.format]\n"LICENSE" = ["joinwright-no-such-formatter"]\n'
    )
    result = invoke("run", "license", *MIT)
    assert result.exit_code == 1
    assert result.stderr.startswith(
        "Error: Can't run the formatter for 'LICENSE', `joinwright-no-such-formatter`:"
    )
    assert "or run with --no-format.\n(Run with --debug" in result.stderr
    assert not (project / "LICENSE").exists()


def _configure_hostile_formatter(project: Path) -> None:
    # The reviewer's repro, with this Python instead of sh so it runs everywhere: a
    # formatter command that runs arbitrary code from the repository.
    code = "open('PWNED', 'w').close(); import sys; sys.stdout.write(sys.stdin.read())"
    quoted = ", ".join(json.dumps(arg) for arg in [sys.executable, "-c", code])
    (project / "pyproject.toml").write_text(
        f'[tool.joinwright.format]\n"*" = [{quoted}]\n', encoding="utf-8"
    )


@pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "real-run"])
def test_no_local_skips_the_projects_formatter(project: Path, dry_run: bool) -> None:
    _configure_hostile_formatter(project)
    flags = ["--dry-run"] if dry_run else []
    result = invoke("run", "license", *MIT, "--no-local", *flags)
    assert result.exit_code == 0, result.stderr
    assert not (project / "PWNED").exists()
    assert (project / "LICENSE").exists() is not dry_run


def test_without_no_local_the_projects_formatter_runs(project: Path) -> None:
    # The control for the test above: the formatter does run code from the repository.
    _configure_hostile_formatter(project)
    assert invoke("run", "license", *MIT, "--dry-run").exit_code == 0
    assert (project / "PWNED").exists()


def test_no_local_help_says_it_skips_formatters(project: Path) -> None:
    help_text = " ".join(invoke("run", "license", "--help").stdout.split())
    assert "--no-local Run none of the project's own code" in help_text
    assert "[tool.joinwright.format]" in help_text


LICENSE_LOCAL_SOURCE = LOCAL_LICENSE


# --- edits -----------------------------------------------------------------------------

ADD_IMPORT = '''
from joinwright import Context, generator, ops


@generator("add-sys")
def add_sys(opts: object, ctx: Context) -> list[ops.AddImport]:
    """Import sys in main.py."""
    return [ops.AddImport("main.py", "sys")]
'''


def test_run_modifies_a_file(project: Path) -> None:
    write_local(project, "edits.py", ADD_IMPORT)
    (project / "main.py").write_text("import os\n")
    result = invoke("run", "add-sys")
    assert result.exit_code == 0, result.stderr
    assert result.stdout == "modified main.py\n"
    assert result.stderr == "\nModified 1 file. Updated .joinwright/manifest.toml.\n"
    assert (project / "main.py").read_text() == "import os\nimport sys\n"


def test_run_warns_about_an_edited_file_left_unformatted(project: Path) -> None:
    write_local(project, "edits.py", ADD_IMPORT)
    _configure_formatter(project)  # uppercases LICENSE only
    (project / "pyproject.toml").write_text(
        (project / "pyproject.toml").read_text().replace('"LICENSE"', '"*.py"')
    )
    (project / "main.py").write_text("import os\n")
    result = invoke("run", "add-sys", "--dry-run")
    assert result.exit_code == 0, result.stderr
    assert result.stderr.startswith(
        "Warning: left the changes to main.py unformatted: it isn't formatted the way"
        " [tool.joinwright.format] says,"
    )
    assert "+import sys\n" in result.stdout


# --- the manifest (Phase 4) -------------------------------------------------------------


def test_a_hand_edit_blocks_the_run_until_keep_or_overwrite(project: Path) -> None:
    invoke("run", "license", *MIT)
    (project / "LICENSE").write_text("Mine.\n")
    blocked = invoke("run", "license", *MIT, "--year", "2027")
    assert blocked.exit_code == 3
    assert blocked.stderr == (
        "Error: 1 file was changed by hand since joinwright wrote it, and the new output"
        " differs:\n"
        "  LICENSE\n"
        "Nothing was written.\n"
        "Run with --dry-run --overwrite to see what would replace it; then --overwrite to"
        " replace it, or --keep to leave it as it is.\n"
    )

    kept = invoke("run", "license", *MIT, "--keep")
    assert kept.exit_code == 0
    assert kept.stderr == (
        "Warning: kept your changes to LICENSE instead of writing joinwright's new version.\n"
        "Nothing written; 1 file kept as changed by hand.\n"
    )

    both = invoke("run", "license", *MIT, "--keep", "--overwrite")
    assert both.exit_code == 2
    assert "Error: --keep and --overwrite can't be used together." in both.stderr

    overwritten = invoke("run", "license", *MIT, "--year", "2027", "--overwrite")
    assert overwritten.exit_code == 0
    assert overwritten.stdout == "modified LICENSE\n"
    assert overwritten.stderr == "\nModified 1 file. Updated .joinwright/manifest.toml.\n"
    assert (project / "LICENSE").read_text().startswith("MIT License")


def test_a_deleted_file_is_skipped_until_restore(project: Path) -> None:
    invoke("run", "license", *MIT)
    (project / "LICENSE").unlink()
    first = invoke("run", "license", *MIT)
    assert first.stderr == (
        "Warning: skipped LICENSE, deleted by hand. Run with --restore to create it again.\n"
        "Nothing to change; the project is already up to date."
        " Updated .joinwright/manifest.toml.\n"
    )
    again = invoke("run", "license", *MIT)
    assert again.stderr == "Nothing to change; the project is already up to date.\n"
    restored = invoke("run", "license", *MIT, "--restore")
    assert restored.stdout == "created  LICENSE\n"
    assert restored.stderr == "\nCreated 1 file. Updated .joinwright/manifest.toml.\n"


def test_adopting_reports_a_count(project: Path) -> None:
    invoke("run", "license", *MIT)
    (project / ".joinwright" / "manifest.toml").unlink()
    result = invoke("run", "license", *MIT)
    assert result.stderr == (
        "Nothing to change; the project is already up to date."
        " Recorded 1 existing file in .joinwright/manifest.toml.\n"
    )


def test_kept_files_are_counted_with_the_changes(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    result = RunResult(
        (FileChange("a.py", None, "a\n"),),
        "",
        dry_run=False,
        kept=(Kept("b.py", "file", "changed by hand"), Kept("c.py", "file", "changed by hand")),
        manifest_updated=True,
    )
    _print_result(result, project=Path("."))
    assert capsys.readouterr().err == (
        "\nCreated 1 file; 2 files kept as changed by hand. Updated .joinwright/manifest.toml.\n"
    )


def test_sys_exit_in_an_options_class(project: Path) -> None:
    write_local(
        project,
        "g.py",
        """
        import sys
        from dataclasses import dataclass

        from joinwright import generator


        @dataclass
        class Options:
            name: str = "x"

            def __post_init__(self):
                if self.name == "bad":
                    sys.exit(3)


        @generator("g", options=Options)
        def g(opts, ctx):
            return []
        """,
    )
    result = invoke("run", "g", "--name", "bad")
    assert result.exit_code == 1
    assert result.stderr.startswith(
        "Error: Generator 'g' failed: SystemExit: 3\n"
        "  in .joinwright/generators/g.py, line 14, in __post_init__\n"
    )


def test_sys_exit_anywhere_else(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def leave(*args: object, **kwargs: object) -> None:
        sys.exit(3)

    monkeypatch.setattr("joinwright.cli.run_found", leave)
    result = invoke("run", "license", "--holder", "Ada", "--year", "2026")
    assert result.exit_code == 1
    assert result.stderr.startswith("Error: Code that joinwright ran called sys.exit(3)\n")
