"""Tests for joinwright.testing, the helpers for testing generators (ADR-0023)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from joinwright import Context, NoOptions, Operation, Plan, execute, generator, ops
from joinwright._formatting import load_formatter
from joinwright.errors import (
    FormatError,
    GeneratorFailedError,
    GeneratorNotFoundError,
    HandEditError,
    InvalidPathError,
    PlanError,
)
from joinwright.testing import UPDATE_SNAPSHOTS, Project, assert_snapshot
from tests.conftest import write_local

LOCAL = '''
from dataclasses import dataclass

from joinwright import generator, ops


@dataclass
class Options:
    name: str


@generator("{name}", options=Options)
def generate(opts, ctx):
    """Add a text file."""
    return [ops.CreateFile(f"{{opts.name}}.txt", "hello\\n")]
'''


@generator("notes")
def notes(opts: NoOptions, ctx: Context) -> list[Operation]:
    """Add notes.txt, and edit app.py if there is one."""
    plan: list[Operation] = [ops.CreateFile("notes.txt", "notes\n")]
    if ctx.exists("app.py"):
        plan.append(ops.AddImport("app.py", "os"))
    return plan


def _source(root: Path, name: str = "service") -> Path:
    write_local(root, "service.py", LOCAL.format(name=name))
    return root


# --- Project: files --------------------------------------------------------------------


def test_files_are_written_and_read_exactly(tmp_path: Path) -> None:
    project = Project(tmp_path / "new" / "app", {"a/b.txt": "caf\u00e9\r\n", "c.txt": ""})
    assert project.root == tmp_path / "new" / "app"
    assert (project.root / "a" / "b.txt").read_bytes() == "caf\u00e9\r\n".encode()
    assert project.read("a/b.txt") == "caf\u00e9\r\n"
    project.write("c.txt", "x\n")
    assert project.read("c.txt") == "x\n"


def test_paths_stay_in_the_project(tmp_path: Path) -> None:
    project = Project(tmp_path / "app")
    with pytest.raises(InvalidPathError):
        project.write("../outside.txt", "x")
    with pytest.raises(InvalidPathError):
        project.read("/etc/hosts")
    with pytest.raises(FileNotFoundError):
        project.read("missing.txt")
    assert not (tmp_path / "outside.txt").exists()


def test_links_out_of_the_project_arent_followed(tmp_path: Path) -> None:
    outside = tmp_path / "out"
    outside.mkdir()
    (outside / "a.txt").write_text("precious\n")
    project = Project(tmp_path / "app")
    (project.root / "link").symlink_to(outside)
    (project.root / "a.txt").symlink_to(outside / "a.txt")
    for path in ["link/a.txt", "link/new.txt", "a.txt"]:
        with pytest.raises(InvalidPathError):
            project.write(path, "overwritten\n")
        with pytest.raises(InvalidPathError):
            project.read(path)
    assert [p.name for p in outside.iterdir()] == ["a.txt"]
    assert (outside / "a.txt").read_text() == "precious\n"


def test_links_inside_the_project_are_followed(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "app").symlink_to(tmp_path / "real")  # the root may be a link itself
    project = Project(tmp_path / "app", {"docs/a.txt": "a\n"})
    (project.root / "link").symlink_to(project.root / "docs")
    project.write("link/a.txt", "b\n")
    assert project.read("docs/a.txt") == project.read("link/a.txt") == "b\n"
    assert project.run(notes).changed_paths == ("notes.txt",)
    assert (tmp_path / "real" / "notes.txt").exists()


def test_an_existing_project_is_used_as_it_is(tmp_path: Path) -> None:
    (tmp_path / "kept.txt").write_text("kept\n")
    assert Project(str(tmp_path), {"new.txt": "new\n"}).read("kept.txt") == "kept\n"


# --- Project.run -----------------------------------------------------------------------


def test_run_by_object(tmp_path: Path) -> None:
    project = Project(tmp_path)
    preview = project.run(notes, dry_run=True)
    assert preview.dry_run and preview.changed_paths == ("notes.txt",)
    assert not (tmp_path / "notes.txt").exists()
    result = project.run(notes)
    assert not result.dry_run
    assert project.read("notes.txt") == "notes\n"


def test_run_by_name_finds_generators_like_the_cli(tmp_path: Path) -> None:
    result = Project(tmp_path).run("license", options={"holder": "Ada", "year": 2026})
    assert result.changed_paths == ("LICENSE",)
    project = Project(_source(tmp_path / "own"))
    assert project.run("service", options={"name": "a"}).changed_paths == ("a.txt",)


def test_generators_from_another_project(tmp_path: Path) -> None:
    source = _source(tmp_path / "source")
    project = Project(tmp_path / "temporary", generators_from=source)
    project.run("service", options={"name": "a"})
    files = sorted(p.relative_to(project.root).as_posix() for p in project.root.rglob("*.*"))
    assert files == [".joinwright", ".joinwright/manifest.toml", "a.txt"]
    assert not (source / "a.txt").exists()
    with pytest.raises(GeneratorNotFoundError):
        project.run("service", options={"name": "a"}, local=False)


def test_generators_from_must_be_a_projects_root(tmp_path: Path) -> None:
    source = _source(tmp_path / "source")
    with pytest.raises(ValueError, match=r"root of a project with a .joinwright/generators"):
        Project(tmp_path / "temporary", generators_from=source / ".joinwright")
    assert not (tmp_path / "temporary").exists()


def test_run_warns_like_joinwright_run(tmp_path: Path) -> None:
    project = Project(_source(tmp_path, name="license"))
    assert project.run("license", options={"name": "a"}).warnings == (
        "running 'license' from .joinwright/generators/service.py, which replaces the"
        " built-in one.",
    )


def test_run_needs_a_generator(tmp_path: Path) -> None:
    def undecorated(opts: NoOptions, ctx: Context) -> list[Operation]:
        return []

    with pytest.raises(TypeError, match=r"not a function; is its @generator decorator missing\?"):
        Project(tmp_path).run(undecorated)  # type: ignore[arg-type]


def test_run_after_hand_edits(tmp_path: Path) -> None:
    @generator("notes")
    def newer(opts: NoOptions, ctx: Context) -> list[Operation]:
        return [ops.CreateFile("notes.txt", "newer\n")]

    project = Project(tmp_path)
    project.run(notes)
    project.write("notes.txt", "mine\n")
    with pytest.raises(HandEditError):
        project.run(newer)
    assert project.run(newer, on_hand_edit="keep").kept
    project.run(newer, on_hand_edit="overwrite")
    assert project.read("notes.txt") == "newer\n"
    (tmp_path / "notes.txt").unlink()
    assert project.run(newer).skipped
    assert project.run(newer, restore=True).has_changes


# --- the environment's tools -----------------------------------------------------------


@pytest.fixture
def tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """A command next to the running Python, in an environment that isn't on PATH."""
    bin_dir = tmp_path / "env" / "bin"
    bin_dir.mkdir(parents=True)
    # Run the real Python by its path: a virtual environment finds its packages by it.
    (bin_dir / "python").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    (bin_dir / "shout").write_text("#!/bin/sh\nexec tr a-z A-Z\n")
    for file in bin_dir.iterdir():
        file.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(bin_dir / "python"))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    return "shout"


def test_the_formatter_finds_the_environments_tools(tmp_path: Path, tool: str) -> None:
    config = f'[tool.joinwright.format]\n"*.txt" = ["{tool}"]\n'
    project = Project(tmp_path / "app", {"pyproject.toml": config})
    project.run(notes)
    assert project.read("notes.txt") == "NOTES\n"
    assert os.environ["PATH"] == "/usr/bin:/bin"  # only the command's PATH changed
    with pytest.raises(FormatError):  # what it would be without
        plan = Plan([ops.CreateFile("other.txt", "x\n")])
        execute(plan, project.root, dry_run=True, formatter=load_formatter(project.root))


@pytest.mark.parametrize(("formatting", "local"), [(False, True), (True, False)])
def test_run_without_formatting(tmp_path: Path, formatting: bool, local: bool) -> None:
    config = '[tool.joinwright.format]\n"*.txt" = ["no-such-command"]\n'
    project = Project(tmp_path, {"pyproject.toml": config})
    project.run(notes, formatting=formatting, local=local)
    assert project.read("notes.txt") == "notes\n"


@pytest.mark.parametrize("path", ["/usr/bin:/bin", None])
def test_python_finds_the_environments_tools(
    tmp_path: Path, tool: str, monkeypatch: pytest.MonkeyPatch, path: str | None
) -> None:
    if path is None:
        monkeypatch.delenv("PATH")
    code = f"import os, shutil; print(shutil.which({tool!r})); print(os.environ['PATH'])"
    found, seen = Project(tmp_path / "app").python("-c", code).splitlines()
    bin_dir = str(tmp_path / "env" / "bin")
    assert found == str(Path(bin_dir, tool))
    assert seen == (f"{bin_dir}:{path}" if path else bin_dir)


# --- Project.python --------------------------------------------------------------------


def test_python_runs_in_the_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "--no-such-option")
    monkeypatch.setenv("COVERAGE_PROCESS_START", "x")
    monkeypatch.setenv("KEPT", "yes")
    code = """
import os, sys
sys.stdout.write(os.path.realpath('.') + '\\n')
sys.stdout.flush()
sys.stderr.write(repr([os.environ.get(k) for k in
    ('PYTEST_ADDOPTS', 'PYTEST_CURRENT_TEST', 'COVERAGE_PROCESS_START', 'KEPT')]))
"""
    output = Project(tmp_path).python("-c", code)
    assert output == f"{tmp_path.resolve()}\n[None, None, None, 'yes']"


def test_python_runs_the_projects_tests(tmp_path: Path) -> None:
    project = Project(tmp_path, {"test_ok.py": "def test_ok() -> None:\n    assert True\n"})
    assert "1 passed" in project.python("-m", "pytest")


def test_python_doesnt_update_the_projects_snapshots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(UPDATE_SNAPSHOTS, "1")
    test = """
from joinwright.testing import assert_snapshot

def test_it():
    assert_snapshot("new", "a.txt")
"""
    project = Project(tmp_path, {"a.txt": "old", "test_it.py": test})
    with pytest.raises(AssertionError, match=r"the text doesn't match a\.txt"):
        project.python("-m", "pytest")
    assert project.read("a.txt") == "old"


def test_python_failing_shows_the_output(tmp_path: Path) -> None:
    project = Project(tmp_path, {"fail.py": "print('before')\nraise SystemExit(3)\n"})
    with pytest.raises(AssertionError) as exc_info:
        project.python("fail.py")
    assert str(exc_info.value) == "`python fail.py` failed with exit code 3:\n\nbefore\n"


@pytest.mark.parametrize("printed", ["", "before"])
def test_python_taking_too_long(tmp_path: Path, printed: str) -> None:
    code = f"import time; print({printed!r}, end='', flush=True); time.sleep(60)"
    project = Project(tmp_path, {"slow.py": code})
    with pytest.raises(AssertionError) as exc_info:
        project.python("slow.py", timeout=1.5)
    message = f"`python slow.py` didn't finish within 1.5 seconds:\n\n{printed}"
    assert str(exc_info.value) == message


# --- Project.assert_idempotent ---------------------------------------------------------


def test_idempotent(tmp_path: Path) -> None:
    project = Project(tmp_path, {"app.py": "x = 1\n"})
    project.assert_idempotent(notes)
    assert project.read("app.py") == "import os\n\nx = 1\n"  # the first run is a real one
    project.assert_idempotent(notes)


def test_a_second_run_that_changes_a_file(tmp_path: Path) -> None:
    @generator("counter")
    def counter(opts: NoOptions, ctx: Context) -> list[Operation]:
        return [ops.CreateFile(f"{len(ctx.glob('*.txt')) + 1}.txt", "x\n")]

    project = Project(tmp_path)
    with pytest.raises(AssertionError) as exc_info:
        project.assert_idempotent(counter)
    message = str(exc_info.value)
    assert message.startswith(
        "running 'counter' a second time changes the project again:\n\n"
        "--- /dev/null\n+++ b/2.txt\n@@ -0,0 +1 @@\n+x\n"
    )
    assert "gives new warnings:\n\n1.txt is no longer generated by counter;" in message
    assert not (tmp_path / "2.txt").exists()  # the second run is a dry run


def test_a_second_run_that_only_warns(tmp_path: Path) -> None:
    @generator("flip")
    def flip(opts: NoOptions, ctx: Context) -> list[Operation]:
        return [] if ctx.exists("a.txt") else [ops.CreateFile("a.txt", "x\n")]

    with pytest.raises(AssertionError) as exc_info:
        Project(tmp_path).assert_idempotent(flip)
    assert str(exc_info.value) == (
        "running 'flip' a second time gives new warnings:\n\na.txt is no longer generated by flip;"
        " remove it if you don't need it."
    )


def test_a_second_run_that_only_changes_the_manifest(tmp_path: Path) -> None:
    write_local(
        tmp_path,
        "adopt.py",
        """
        from joinwright import generator, ops

        @generator("adopt")
        def adopt(opts, ctx):
            plan = [ops.CreateFile("a.txt", "x\\n")]
            return [*plan, ops.CreateFile("b.txt", "y\\n")] if ctx.exists("a.txt") else plan
        """,
    )
    with pytest.raises(AssertionError) as exc_info:
        Project(tmp_path, {"b.txt": "y\n"}).assert_idempotent("adopt")
    assert str(exc_info.value) == (
        "running 'adopt' a second time changes .joinwright/manifest.toml, but no other file"
    )


def test_a_generator_that_fails_the_second_time(tmp_path: Path) -> None:
    @generator("stamp")
    def stamp(opts: NoOptions, ctx: Context) -> list[Operation]:
        if ctx.exists("a.txt"):
            raise ValueError("a.txt is already there")
        return [ops.CreateFile("a.txt", "x\n")]

    with pytest.raises(AssertionError) as exc_info:
        Project(tmp_path).assert_idempotent(stamp)
    assert str(exc_info.value) == (
        "running 'stamp' a second time fails:\n\nGeneratorFailedError: generator 'stamp'"
        " failed: ValueError: a.txt is already there"
    )
    assert isinstance(exc_info.value.__cause__, GeneratorFailedError)


def test_an_op_that_fails_the_second_time(tmp_path: Path) -> None:
    @generator("edit")
    def edit(opts: NoOptions, ctx: Context) -> list[Operation]:
        path = "missing.py" if ctx.exists("a.py") else "a.py"
        return [ops.CreateFile("a.py", ""), ops.AddImport(path, "os")]

    with pytest.raises(AssertionError, match=r"^running 'edit' a second time fails:") as exc_info:
        Project(tmp_path).assert_idempotent(edit)
    assert isinstance(exc_info.value.__cause__, PlanError)
    assert str(exc_info.value.__cause__) in str(exc_info.value)


def test_a_first_run_that_fails_keeps_its_error(tmp_path: Path) -> None:
    @generator("broken")
    def broken(opts: NoOptions, ctx: Context) -> list[Operation]:
        raise ValueError("no")

    with pytest.raises(GeneratorFailedError, match=r"^generator 'broken' failed: ValueError: no$"):
        Project(tmp_path).assert_idempotent(broken)


def test_warnings_both_runs_give_are_fine(tmp_path: Path) -> None:
    @generator("deps")
    def deps(opts: NoOptions, ctx: Context) -> list[Operation]:
        return [ops.AddDependency("pyproject.toml", "rich")]

    project = Project(tmp_path, {"pyproject.toml": "[tool.poetry]\n"})
    assert project.run(deps, dry_run=True).warnings
    project.assert_idempotent(deps)


def test_op_order_that_needs_two_runs_is_caught(tmp_path: Path) -> None:
    @generator("order")
    def order(opts: NoOptions, ctx: Context) -> list[Operation]:
        return [
            ops.AddDependency("pyproject.toml", "rich"),
            ops.SetKey("pyproject.toml", "project.name", "app"),
        ]

    project = Project(tmp_path, {"pyproject.toml": "[tool.x]\na = 1\n"})
    with pytest.raises(PlanError, match=r"the plan's operations are in the wrong order"):
        project.assert_idempotent(order)


# --- assert_snapshot -------------------------------------------------------------------


@pytest.fixture(autouse=True)
def compare_snapshots(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests say themselves when to update."""
    monkeypatch.delenv(UPDATE_SNAPSHOTS, raising=False)


def test_updating_and_matching_a_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "snapshots" / "a.txt"
    text = "a\r\nb\n\u00e9"
    monkeypatch.setenv(UPDATE_SNAPSHOTS, "1")
    assert_snapshot(text, path)
    assert path.read_bytes() == text.encode()
    monkeypatch.delenv(UPDATE_SNAPSHOTS)
    assert_snapshot(text, str(path))


@pytest.mark.parametrize("value", ["", "0"])
def test_updating_is_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    path = tmp_path / "a.txt"
    path.write_text("old")
    monkeypatch.setenv(UPDATE_SNAPSHOTS, value)
    with pytest.raises(AssertionError):
        assert_snapshot("new", path)
    assert path.read_text() == "old"


def test_a_snapshot_that_isnt_text(tmp_path: Path) -> None:
    path = tmp_path / "a.txt"
    path.write_bytes(b"\xff")
    with pytest.raises(AssertionError) as exc_info:
        assert_snapshot("a", path)
    assert str(exc_info.value) == (
        f"the snapshot {path} isn't UTF-8 text; run the tests with"
        " JOINWRIGHT_UPDATE_SNAPSHOTS=1 to write it again"
    )


def test_a_missing_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(AssertionError) as exc_info:
        assert_snapshot("a\n", "snapshots/a.txt")
    assert str(exc_info.value) == (
        f"there's no snapshot {Path('snapshots/a.txt')}; run the tests with"
        " JOINWRIGHT_UPDATE_SNAPSHOTS=1 to create it"
    )
    assert not (tmp_path / "snapshots").exists()


@pytest.mark.parametrize(
    ("snapshot", "text", "diff"),
    [
        ("a\nb\n", "a\nc\n", "@@ -1,2 +1,2 @@\n a\n-b\n+c\n"),
        ("a\n", "a", "@@ -1 +1 @@\n-a\n+a\n\\ No newline at end of file\n"),
        ("a\n", "a\r\n", "@@ -1 +1 @@\n-a\n+a\\r\n"),
        ("", "a\n", "@@ -0,0 +1 @@\n+a\n"),
    ],
)
def test_a_different_snapshot(tmp_path: Path, snapshot: str, text: str, diff: str) -> None:
    path = tmp_path / "a.txt"
    path.write_text(snapshot, encoding="utf-8", newline="")
    with pytest.raises(AssertionError) as exc_info:
        assert_snapshot(text, path)
    assert str(exc_info.value) == (
        f"the text doesn't match {path}:\n\n--- snapshot\n+++ actual\n{diff}\n"
        "If the new text is right, run the tests again with JOINWRIGHT_UPDATE_SNAPSHOTS=1 and"
        " review the change."
    )


# --- the module ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("imported", "absent"), [("joinwright", "joinwright.testing"), ("joinwright.testing", "pytest")]
)
def test_what_an_import_leaves_out(imported: str, absent: str) -> None:
    code = f"import sys, {imported}; sys.exit({absent!r} in sys.modules)"
    subprocess.run([sys.executable, "-c", code], check=True, timeout=60)
