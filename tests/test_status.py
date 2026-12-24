import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from joinwright import Plan, execute, ops
from joinwright._cli import cli
from joinwright._manifest import MANIFEST_PATH, EditRecord, Manifest, RunKey, Table, dumps
from joinwright._status import Entry, status, summarize
from joinwright.anchors import Class, Module, Variable

MAIN = "class A:\n    pass\n"


def test_no_manifest(tmp_path: Path) -> None:
    assert status(tmp_path) is None
    result = CliRunner().invoke(cli, ["status", "--project", str(tmp_path)])
    assert result.exit_code == 0
    assert result.stderr == (
        "No .joinwright/manifest.toml; joinwright hasn't recorded anything in this project yet.\n"
    )


def test_every_state(tmp_path: Path) -> None:
    (tmp_path / "main.py").write_text(MAIN + "\n\nV = []\n")
    (tmp_path / "bad.py").write_text("x = 1\n")
    plan = [
        ops.CreateFile("a.txt", "a\n"),
        ops.CreateFile("b.txt", "b\n"),
        ops.CreateFile("c.txt", "c\n"),
        ops.InsertInto("main.py", Module(), "def f():\n    return 1\n"),
        ops.InsertInto("main.py", Module(), "def g():\n    return 1\n"),
        ops.InsertInto("main.py", Class("A"), "x = 1"),
        ops.AddImport("main.py", "os"),
        ops.AppendToList("main.py", Variable("V"), "2"),
        ops.InsertInto("bad.py", Module(), "y = 2"),
    ]
    execute(Plan(plan), tmp_path, dry_run=False, generator="gen")
    execute(Plan(plan[:2]), tmp_path, dry_run=False, generator="gen")  # c.txt goes stale
    (tmp_path / "b.txt").write_text("mine\n")
    (tmp_path / "a.txt").unlink()
    main = (tmp_path / "main.py").read_text()
    (tmp_path / "main.py").write_text(
        main.replace("    x = 1", "    pass").replace("return 1\n\n\ndef g", "return 2\n\n\ndef g")
    )
    (tmp_path / "bad.py").write_text("x = (\n")
    states = [
        (entry.path, entry.what, entry.state, entry.stale) for entry in status(tmp_path) or ()
    ]
    assert states == [
        ("a.txt", "file", "deleted", False),
        ("b.txt", "file", "changed by hand", False),
        ("c.txt", "file", "ok", True),
        ("bad.py", "y = 2", "doesn't parse", True),
        ("main.py", "import os", "ok", True),
        ("main.py", "2 in V", "ok", True),
        ("main.py", "x = 1", "removed by hand", True),
        ("main.py", "function 'f'", "changed by hand", True),
        ("main.py", "function 'g'", "ok", True),
    ]


def test_unknown_kinds_and_missing_files(tmp_path: Path) -> None:
    run = RunKey("gen")
    module = Table.of({"kind": "Module"})
    edits = (
        EditRecord("gone.py", "InsertInto", run, code="x = 1", anchor=module),
        EditRecord("a.py", "pkg:Op", run, fields=Table.of({})),
        EditRecord("a.toml", "InsertInto", run, code="x = 1", anchor=module),
        EditRecord("b.py", "InsertInto", run, code="x = (", anchor=module),
    )
    (tmp_path / ".joinwright").mkdir()
    (tmp_path / MANIFEST_PATH).write_text(dumps(Manifest({}, edits)))
    (tmp_path / "a.toml").write_text("")
    (tmp_path / "b.py").write_text("")
    states = {entry.path: entry.state for entry in status(tmp_path) or ()}
    assert states == {
        "gone.py": "removed by hand",
        "a.py": "unknown kind",
        "a.toml": "unknown kind",
        "b.py": "can't be checked",
    }


def test_summaries() -> None:
    def entry(kind: str, state: str) -> Entry:
        return Entry("p", "g", "w", kind, state)  # type: ignore[arg-type]

    assert summarize((entry("file", "ok"),)) == (
        "The one recorded file or edit is as joinwright left it."
    )
    assert (
        summarize(
            (
                entry("file", "changed by hand"),
                entry("edit", "removed by hand"),
                entry("edit", "removed by hand"),
            )
        )
        == "2 edits removed by hand; 1 file changed by hand."
    )


def test_the_cli_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "main.py").write_text("")
    long = "app.include_router(invoices.router, prefix='/v1', tags=['invoices'])"
    plan = Plan([ops.CreateFile("a.txt", "a\n"), ops.InsertInto("main.py", Module(), long)])
    execute(plan, tmp_path, dry_run=False, generator="route", options={"name": "x"})
    monkeypatch.setenv("COLUMNS", "70")
    result = CliRunner().invoke(cli, ["status", "--project", str(tmp_path)])
    assert result.stdout == (
        "PATH      GENERATOR   WHAT                                       STATE\n"
        "a.txt     route       file                                       ok\n"
        "main.py   route       app.include_router(invoices.router, pre…   ok\n"
    )
    assert result.stderr == "\nAll 2 recorded files and edits are as joinwright left them.\n"


def test_an_empty_manifest(tmp_path: Path) -> None:
    (tmp_path / ".joinwright").mkdir()
    (tmp_path / MANIFEST_PATH).write_text("version = 1\n")
    result = CliRunner().invoke(cli, ["status", "--project", str(tmp_path)])
    assert result.stdout == ""
    assert result.stderr == "Nothing is recorded in .joinwright/manifest.toml.\n"


@pytest.mark.skipif(sys.platform == "win32", reason="needs symlinks")
def test_files_that_cant_be_read(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / "main.py").write_text("")
    (project / "out.py").write_text("")
    plan = [
        ops.CreateFile("a.txt", "a\n"),
        ops.CreateFile("b.txt", "b\n"),
        ops.InsertInto("main.py", Module(), "x = 1"),
        ops.InsertInto("out.py", Module(), "x = 1"),
    ]
    execute(Plan(plan), project, dry_run=False, generator="gen")
    (tmp_path / "outside.txt").write_text("b\n")
    for name in ("a.txt", "b.txt", "out.py"):
        (project / name).unlink()
    (project / "a.txt").mkdir()
    (project / "b.txt").symlink_to(tmp_path / "outside.txt")
    (project / "out.py").symlink_to(tmp_path / "outside.txt")
    (project / "main.py").write_bytes(b"\xff\xfe")
    states = {entry.path: entry.state for entry in status(project) or ()}
    assert set(states.values()) == {"can't be read"}
    assert len(states) == 4
    result = CliRunner().invoke(cli, ["status", "--project", str(project)])
    assert result.exit_code == 0
    assert result.stderr.endswith("2 edits can't be read; 2 files can't be read.\n")


def test_what_is_cut_no_shorter_than_24_characters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "main.py").write_text("")
    code = "app.include_router(invoices.router)"
    execute(
        Plan([ops.InsertInto("main.py", Module(), code)]), tmp_path, dry_run=False, generator="g"
    )
    monkeypatch.setenv("COLUMNS", "40")
    result = CliRunner().invoke(cli, ["status", "--project", str(tmp_path)])
    assert result.stdout.splitlines()[1] == "main.py   g           app.include_router(invo…   ok"


@pytest.mark.parametrize("path", ["a.toml", "a.json", "a.yaml"])
def test_a_config_file_that_doesnt_parse(tmp_path: Path, path: str) -> None:
    (tmp_path / path).write_text("{}\n" if path == "a.json" else "")
    execute(Plan([ops.SetKey(path, "a", 1)]), tmp_path, dry_run=False, generator="gen")
    (tmp_path / path).write_text("a: [ = {")
    [entry] = status(tmp_path) or ()
    assert entry.state == "doesn't parse"
