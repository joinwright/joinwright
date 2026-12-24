"""``joinwright new-generator``: scaffolding a project-local generator (ADR-0025)."""

import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from joinwright._cli import cli
from joinwright._discovery import discover
from joinwright.testing import Project
from tests.conftest import InstallPackage, write_local

FILES = [
    ".joinwright/generators/service.py",
    ".joinwright/generators/templates/service.txt.j2",
    ".joinwright/tests/pytest.ini",
    ".joinwright/tests/test_service_generator.py",
]
TESTS = ".joinwright/tests"
INI = "[tool.pytest.ini_options]\n"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    """An empty project, which is also the current directory."""
    monkeypatch.chdir(tmp_path)
    return Project(tmp_path)


def new(*args: str) -> Result:
    return CliRunner().invoke(cli, ["new-generator", *args])


def _files(project: Project) -> list[str]:
    files = (p.relative_to(project.root) for p in project.root.rglob("*") if p.is_file())
    return sorted(f.as_posix() for f in files if "__pycache__" not in f.parts)


# --- what it writes --------------------------------------------------------------------


def test_creates_a_generator(project: Project) -> None:
    result = new("service")
    assert result.exit_code == 0
    assert result.stdout == "".join(f"created  {path}\n" for path in FILES)
    assert result.stderr == (
        "\nCreated 4 files.\n"
        "Try it with 'joinwright run service --help', and test it with"
        " 'pytest .joinwright/tests'.\n"
    )
    assert _files(project) == FILES  # nothing in a manifest
    assert project.read(FILES[1]) == "Hello from {{ name }}!\n"
    found = discover(project.root).get("service")
    assert found.source.detail == FILES[0]
    assert found.generator.description == "Say what this generates."
    assert "hasn't recorded anything" in CliRunner().invoke(cli, ["status"]).stderr


def test_what_it_creates_works(project: Project) -> None:
    for name in ["service", "docker-compose", "class", "ops", "x1"]:  # also awkward names
        assert new(name).exit_code == 0
    assert "10 passed" in project.python("-m", "pytest", TESTS)
    project.python("-m", "ruff", "check", "--isolated", ".joinwright")
    project.python("-m", "ruff", "format", "--isolated", "--check", ".joinwright")
    for path in ["generators/docker-compose.py", "tests/test_docker-compose_generator.py"]:
        project.python("-m", "mypy", "--strict", f".joinwright/{path}")
    project.assert_idempotent("docker-compose", options={"name": "invoices"})
    assert project.read("invoices.txt") == "Hello from invoices!\n"


def test_a_plain_pytest_run_leaves_the_tests_out(project: Project) -> None:
    new("service")
    project.write("tests/test_service_generator.py", "def test_ok() -> None: ...\n")
    assert "1 passed" in project.python("-m", "pytest")


@pytest.mark.parametrize(
    "files",
    [
        {"pyproject.toml": f"{INI}addopts = '--cov=app --cov-fail-under=95'\n"},
        {"pyproject.toml": f"{INI}addopts = '--no-such-option'\n"},
        {"pytest.toml": "[pytest]\naddopts = ['--no-such-option']\n"},
        {"conftest.py": "import no_such_module\n"},
    ],
    ids=["coverage gate", "missing plugin", "pytest.toml", "conftest.py"],
)
def test_the_projects_pytest_setup_doesnt_apply(project: Project, files: dict[str, str]) -> None:
    for path, text in files.items():
        project.write(path, text)
    new("service")
    assert "2 passed" in project.python("-m", "pytest", TESTS)
    (project.root / TESTS / "pytest.ini").unlink()  # what it would be without
    with pytest.raises(AssertionError, match="failed with exit code"):
        project.python("-m", "pytest", TESTS)


def test_a_shared_pytest_ini_is_kept(project: Project) -> None:
    new("service")
    project.write(f"{TESTS}/pytest.ini", "[pytest]\naddopts = -q\n")
    result = new("other")
    assert result.exit_code == 0
    assert "pytest.ini" not in result.stdout and "Created 3 files." in result.stderr
    assert project.read(f"{TESTS}/pytest.ini") == "[pytest]\naddopts = -q\n"


# --- options ---------------------------------------------------------------------------


def test_dry_run(project: Project) -> None:
    result = new("service", "--dry-run")
    assert result.exit_code == 0
    assert '+@generator("service", options=Options, identity=("name",))\n' in result.stdout
    assert result.stderr == "\nDry run: would create 4 files. Nothing was written.\n"
    assert _files(project) == []


def test_files_are_formatted(project: Project) -> None:
    code = "import sys; sys.stdout.write(sys.stdin.read().replace('Say', 'SAY'))"
    config = f"[tool.joinwright.format]\n'*.py' = ['{sys.executable}', '-c', \"\"\"{code}\"\"\"]\n"
    project.write("pyproject.toml", config)
    for name, flags in [("a", ["--no-format"]), ("b", ["--no-local"]), ("c", [])]:
        assert new(name, *flags).exit_code == 0
        shouted = "SAY" in project.read(f".joinwright/generators/{name}.py")
        assert shouted == (not flags)


@pytest.mark.parametrize("directory", ["api", "my api", 'a "b" $HOME `c`', "it's"])
def test_the_next_commands_work_from_here(project: Project, directory: str) -> None:
    (project.root / directory).mkdir()
    result = new("service", "--project", directory)
    assert result.exit_code == 0
    line = result.stderr.splitlines()[-1]
    run, test = line.removeprefix("Try it with '").removesuffix("'.").split("', and test it with '")
    assert _words(run) == ["joinwright", "run", "service", "--help", "--project", directory]
    assert _words(test) == ["pytest", f"{directory}/.joinwright/tests"]
    assert CliRunner().invoke(cli, _words(run)[1:]).exit_code == 0
    assert "2 passed" in project.python("-m", *_words(test))


def _words(command: str) -> list[str]:
    """What a shell passes on for ``command``."""
    script = f"printf '%s\\n' {command}"
    done = subprocess.run(["sh", "-c", script], check=True, capture_output=True, text=True)
    return done.stdout.splitlines()


def test_the_next_commands_with_a_plain_path(project: Project) -> None:
    (project.root / "api").mkdir()
    assert new("service", "--project", "api").stderr.endswith(
        "Try it with 'joinwright run service --help --project api', and test it with"
        " 'pytest api/.joinwright/tests'.\n"
    )
    here = new("other", "--project", str(project.root)).stderr
    assert "'pytest .joinwright/tests'" in here and "--project" not in here


# --- when it stops ---------------------------------------------------------------------


@pytest.mark.parametrize("name", ["MyService", "my_service", "a/b", "../x", ""])
def test_names_that_arent_valid(project: Project, name: str) -> None:
    result = new(name)
    assert result.exit_code == 2
    assert f"Error: Generator name {name!r} is not valid: use lowercase" in result.stderr
    assert result.stderr.startswith("Usage: joinwright new-generator [OPTIONS] NAME\n")
    assert _files(project) == []


def test_a_name_the_project_uses(project: Project) -> None:
    source = 'from joinwright import generator\n\n@generator("changelog")\ndef g(o, c): return []\n'
    write_local(project.root, "docs.py", source)
    result = new("changelog")
    assert result.exit_code == 3
    assert result.stderr == (
        "Error: This project already has a generator named 'changelog', in"
        " .joinwright/generators/docs.py.\nChoose another name, or edit that one.\n"
    )
    assert _files(project) == [".joinwright/generators/docs.py"]

    write_local(project.root, "more.py", source)  # defined twice, so neither is usable
    result = new("changelog", "--dry-run")
    assert result.exit_code == 3
    assert "in .joinwright/generators/docs.py and .joinwright/generators/more.py." in result.stderr


def test_a_file_in_the_way(project: Project) -> None:
    write_local(project.root, "service.py", "# Mine.\n")
    for flags in [[], ["--no-local"], ["--dry-run"]]:
        result = new("service", *flags)
        assert result.exit_code == 3
        assert result.stderr == (
            "Error: Render '.joinwright/generators/service.py': the file already exists with"
            " different content, and joinwright won't overwrite it.\n"
            "Choose another name, or move that file and run again.\n"
        )
    assert _files(project) == [".joinwright/generators/service.py"]


def test_a_template_in_the_way(project: Project) -> None:
    project.write(FILES[1], "Ours.\n")
    result = new("service")
    assert result.exit_code == 3
    assert f"Render '{FILES[1]}': the file already exists" in result.stderr
    assert result.stderr.endswith("\nChoose another name, or move that file and run again.\n")
    assert _files(project) == [FILES[1]]


def test_no_local_runs_none_of_the_projects_code(project: Project) -> None:
    write_local(project.root, "other.py", "raise SystemExit('ran')\n")
    assert new("service", "--no-local").exit_code == 0


def test_running_it_again(project: Project) -> None:
    new("service")
    assert new("service").exit_code == 3
    result = new("service", "--no-local")  # only the files are checked
    assert result.exit_code == 0
    assert result.stderr == "Nothing to change; the project is already up to date.\n"


# --- warnings --------------------------------------------------------------------------


def test_a_built_ins_name(project: Project) -> None:
    result = new("license")
    assert result.exit_code == 0
    assert result.stderr.startswith(
        "Warning: generator 'license' from .joinwright/generators/license.py replaces the"
        " built-in one.\n"
    )
    assert "2 passed" in project.python("-m", "pytest", TESTS)


def test_a_packages_name(project: Project, install_package: InstallPackage) -> None:
    source = 'from joinwright import generator\n\n@generator("license")\ndef g(o, c): return []\n'
    install_package("acme", files={"acme.py": source}, entry_points={"license": "acme:g"})
    assert new("license").stderr.startswith(
        "Warning: generator 'license' from .joinwright/generators/license.py replaces the ones"
        " from acme 1.0.0 and the built-in one.\n"
    )


def test_a_local_file_that_doesnt_load(project: Project) -> None:
    write_local(project.root, "broken.py", "import no_such_module\n")
    result = new("service")
    assert result.exit_code == 0
    assert result.stderr.startswith(
        "Warning: could not load .joinwright/generators/broken.py: ModuleNotFoundError:"
    )


# --- the command -----------------------------------------------------------------------


def test_help_and_debug(project: Project) -> None:
    help_text = new("--help").stdout
    assert "NAME is the generator's name, e.g. fastapi-router." in help_text
    for flag in ["--dry-run", "--project", "--no-local", "--no-format", "--debug"]:
        assert flag in help_text
    for flag in ["--keep", "--overwrite", "--restore"]:
        assert flag not in help_text
    assert "new-generator" not in CliRunner().invoke(cli, ["list"]).stdout
    project.write("pyproject.toml", "[broken\n")
    assert "(Run with --debug to see the full traceback.)" in new("service").stderr
    assert "Traceback (most recent call last)" in new("service", "--debug").stderr
