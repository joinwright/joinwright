"""CreateOnce: files that are only a starting point (ADR-0024)."""

import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from joinwright import (
    Context,
    Generator,
    NoOptions,
    Operation,
    Plan,
    Templates,
    execute,
    generator,
    ops,
)
from joinwright._manifest import MANIFEST_PATH, loads
from joinwright._status import status
from joinwright.errors import (
    HandEditError,
    InvalidPathError,
    PlanError,
    TemplateNotFoundError,
    WorkspaceError,
)
from joinwright.testing import Project

ONCE = ops.CreateOnce(ops.CreateFile("a.txt", "start\n"))
OTHER = ops.CreateFile("other.txt", "other\n")


@dataclass
class Options:
    title: str


@generator("adr", options=Options)
def adr(opts: Options, ctx: Context) -> list[Operation]:
    """Add a numbered decision record, or find the one with the title."""
    slug = opts.title.lower().replace(" ", "-")
    records = [re.split(r"[/-]", p, maxsplit=1)[1] for p in ctx.glob("adr/*.md")]
    same = [r for r in records if r.split("-", 1)[1] == f"{slug}.md"]
    name = same[0] if same else f"{len(records) + 1:04}-{slug}.md"
    return [ops.CreateOnce(ops.CreateFile(f"adr/{name}", f"# {opts.title}\n"))]


def _files_recorded(project: Project) -> list[str]:
    return sorted(loads(project.read(MANIFEST_PATH)).files)


# --- the operation ---------------------------------------------------------------------


def test_wraps_an_operation_that_creates_a_file() -> None:
    assert ONCE.path == "a.txt"
    assert ops.CreateOnce(ops.Render("t.j2", "b/c.txt", once=True)).path == "b/c.txt"
    with pytest.raises(PlanError, match=r"^CreateOnce: expected .* or Render, not SetKey"):
        ops.CreateOnce(ops.SetKey("a.toml", "a", 1))  # type: ignore[arg-type]


# --- a generator that uses it ----------------------------------------------------------


@pytest.mark.parametrize("on_hand_edit", ["stop", "keep", "overwrite"])
@pytest.mark.parametrize("restore", [False, True])
def test_run_edit_and_run_again(tmp_path: Path, on_hand_edit: str, restore: bool) -> None:
    project = Project(tmp_path, {"adr/0001-start.md": "# Start\n"})
    options = {"title": "Caching"}
    first = project.run(adr, options=options)
    assert first.changed_paths == ("adr/0002-caching.md",)
    assert not first.manifest_updated and status(tmp_path) is None
    project.write("adr/0002-caching.md", "# Caching\n\nWe cache.\n")

    again = project.run(adr, options=options, on_hand_edit=on_hand_edit, restore=restore)  # type: ignore[arg-type]
    assert not again.has_changes and not again.manifest_updated
    assert (again.warnings, again.kept, again.skipped) == ((), (), ())
    assert project.read("adr/0002-caching.md") == "# Caching\n\nWe cache.\n"
    assert status(tmp_path) is None


def test_is_idempotent(tmp_path: Path) -> None:
    Project(tmp_path).assert_idempotent(adr, options={"title": "Use Postgres"})


def test_a_deleted_file_is_created_again(tmp_path: Path) -> None:
    project = Project(tmp_path)
    project.run(adr, options={"title": "Caching"})
    (tmp_path / "adr/0001-caching.md").unlink()
    result = project.run(adr, options={"title": "Caching"})
    assert result.changed_paths == ("adr/0001-caching.md",)
    assert result.warnings == ()


def test_the_rest_of_the_plan_is_recorded(tmp_path: Path) -> None:
    @generator("both")
    def both(opts: NoOptions, ctx: Context) -> list[Operation]:
        return [ONCE, OTHER]

    project = Project(tmp_path)
    project.assert_idempotent(both)
    assert _files_recorded(project) == ["other.txt"]


# --- creating and leaving alone --------------------------------------------------------


@pytest.mark.parametrize("generator_name", [None, "gen"])
def test_creates_formatted_and_leaves_what_is_there(
    tmp_path: Path, generator_name: str | None
) -> None:
    def shout(path: str, text: str) -> str:
        return text.upper()

    def run() -> bool:
        plan = Plan([ONCE])
        return execute(
            plan, tmp_path, dry_run=False, formatter=shout, generator=generator_name
        ).has_changes

    assert run()
    assert (tmp_path / "a.txt").read_text() == "START\n"
    (tmp_path / "a.txt").write_text("mine\n")
    assert not run()
    assert (tmp_path / "a.txt").read_text() == "mine\n"


@pytest.mark.parametrize("generator_name", [None, "gen"])
def test_a_file_that_isnt_text_is_left_alone(tmp_path: Path, generator_name: str | None) -> None:
    (tmp_path / "a.txt").write_bytes(b"\xff\x00")
    result = execute(Plan([ONCE, OTHER]), tmp_path, dry_run=False, generator=generator_name)
    assert result.changed_paths == ("other.txt",)
    assert result.warnings == ()
    assert (tmp_path / "a.txt").read_bytes() == b"\xff\x00"


def test_a_template_is_rendered_only_to_create_the_file(tmp_path: Path) -> None:
    (tmp_path / "templates").mkdir()
    plan = Plan(
        [ops.CreateOnce(ops.Render("missing.j2", "a.txt"))],
        templates=Templates.from_directory(tmp_path / "templates"),
    )
    with pytest.raises(TemplateNotFoundError, match=r"^Render 'a.txt': template 'missing.j2'"):
        execute(plan, tmp_path, dry_run=True)
    (tmp_path / "a.txt").write_text("mine\n")
    assert not execute(plan, tmp_path, dry_run=True).has_changes


def test_a_generator_without_templates(tmp_path: Path) -> None:
    @generator("bare")
    def bare(opts: NoOptions, ctx: Context) -> list[Operation]:
        return [ops.CreateOnce(ops.Render("x.j2", "x.txt"))]

    with pytest.raises(PlanError, match=r"^generator 'bare' uses Render but has no templates"):
        Project(tmp_path).run(bare)


def test_paths_that_cant_be_created(tmp_path: Path) -> None:
    (tmp_path / "a.txt").mkdir()
    with pytest.raises(WorkspaceError, match="is a directory"):
        execute(Plan([ONCE]), tmp_path, dry_run=True)
    manifest = ops.CreateOnce(ops.CreateFile(MANIFEST_PATH, ""))
    for name in [None, "gen"]:
        with pytest.raises(PlanError, match=r"joinwright writes .* itself$"):
            execute(Plan([manifest]), tmp_path, dry_run=True, generator=name)


def test_links(tmp_path: Path) -> None:
    project = tmp_path / "app"
    project.mkdir()
    (project / "a.txt").symlink_to(project / "real.txt")  # nothing there yet
    execute(Plan([ONCE]), project, dry_run=False)
    assert (project / "real.txt").read_text() == "start\n"
    (project / "out").symlink_to(tmp_path)
    with pytest.raises(InvalidPathError):
        outside = ops.CreateOnce(ops.CreateFile("out/b.txt", ""))
        execute(Plan([outside]), project, dry_run=False)


# --- with other operations in the plan -------------------------------------------------


@pytest.mark.parametrize("exists", [False, True])
@pytest.mark.parametrize("generator_name", [None, "gen"])
@pytest.mark.parametrize(
    ("plan", "message"),
    [
        (
            [ONCE, ONCE.op],
            "CreateFile 'a.txt': the plan already creates the file, with CreateOnce",
        ),
        (
            [ONCE.op, ONCE],
            "CreateOnce 'a.txt': the plan already creates the file, with CreateFile",
        ),
        (
            [ONCE, ops.CreateOnce(ops.CreateFile("a.txt", "other\n"))],
            "CreateOnce 'a.txt': the plan already creates the file, with CreateOnce",
        ),
    ],
)
def test_two_operations_creating_the_file(
    tmp_path: Path,
    plan: list[Operation],
    message: str,
    generator_name: str | None,
    exists: bool,
) -> None:
    if exists:
        (tmp_path / "a.txt").write_text("mine\n")
    with pytest.raises(PlanError) as exc_info:
        execute(Plan([OTHER, *plan]), tmp_path, dry_run=False, generator=generator_name)
    assert str(exc_info.value).startswith(message)
    assert exc_info.value.hint is None  # not --overwrite: the mistake is in the plan
    assert not (tmp_path / "other.txt").exists()


def test_the_same_operation_twice_is_fine(tmp_path: Path) -> None:
    again = ops.CreateOnce(ops.CreateFile("a.txt", "start\n"))
    result = execute(Plan([ONCE, again, OTHER, OTHER]), tmp_path, dry_run=False, generator="gen")
    assert result.changed_paths == ("a.txt", "other.txt")


@generator("edited")
def edited(opts: NoOptions, ctx: Context) -> list[Operation]:
    return [ops.CreateOnce(ops.CreateFile("app.py", "x = 1\n")), ops.AddImport("app.py", "os")]


def test_edits_to_the_file(tmp_path: Path) -> None:
    project = Project(tmp_path)
    project.assert_idempotent(edited)
    assert project.read("app.py") == "import os\n\nx = 1\n"
    assert _files_recorded(project) == []
    project.write("app.py", "import os\n\nx = 2\n")
    assert project.run(edited).warnings == ()
    # The file is new again, so its edits are too: they weren't removed by hand.
    (tmp_path / "app.py").unlink()
    assert project.run(edited).warnings == ()
    assert project.read("app.py") == "import os\n\nx = 1\n"


# --- a generator that changes to CreateOnce --------------------------------------------


@generator("gen", options=Options)
def before(opts: Options, ctx: Context) -> list[Operation]:
    return [ops.CreateFile("a.txt", "start\n"), OTHER]


@generator("gen", options=Options)
def after(opts: Options, ctx: Context) -> list[Operation]:
    return [ONCE, OTHER]


ONE, TWO = Options("one"), Options("two")


def test_takes_the_file_out_of_the_manifest(tmp_path: Path) -> None:
    project = Project(tmp_path)
    project.run(before, options=ONE)
    project.write("a.txt", "mine\n")
    with pytest.raises(HandEditError):
        project.run(before, options=ONE)
    result = project.run(after, options=ONE)
    assert not result.has_changes and result.warnings == () and result.manifest_updated
    assert _files_recorded(project) == ["other.txt"]
    assert not project.run(after, options=ONE).manifest_updated


def test_a_file_another_run_shares_stays_recorded(tmp_path: Path) -> None:
    project = Project(tmp_path)
    project.run(before, options=ONE)
    project.run(before, options=TWO)
    assert project.run(after, options=ONE).warnings == ()
    (record,) = [r for r in loads(project.read(MANIFEST_PATH)).files.values() if r.path == "a.txt"]
    assert [dict(run.options) for run in record.runs] == [{"title": "two"}]
    project.run(after, options=TWO)
    assert _files_recorded(project) == ["other.txt"]


@pytest.mark.parametrize("shared", [False, True])
def test_a_file_deleted_before_the_change_stays_deleted(tmp_path: Path, shared: bool) -> None:
    project = Project(tmp_path)
    project.run(before, options=ONE)
    if shared:
        project.run(before, options=TWO)
    (tmp_path / "a.txt").unlink()
    first = project.run(after, options=ONE)
    assert first.warnings == (
        "skipped a.txt, deleted by hand. Run with --restore to create it again.",
    )
    second = project.run(after, options=ONE)
    assert second.warnings == () and [s.path for s in second.skipped] == ["a.txt"]
    assert not (tmp_path / "a.txt").exists()

    project.run(after, options=ONE, restore=True)
    assert project.read("a.txt") == "start\n"
    recorded = loads(project.read(MANIFEST_PATH)).files
    assert ("a.txt" in recorded) == shared
    if shared:
        assert not recorded["a.txt"].removed


@generator("web", options=Options)
def web(opts: Options, ctx: Context) -> list[Operation]:
    return [ops.CreateOnce(ops.CreateFile("a.txt", "web\n"))]


@pytest.mark.parametrize(
    ("other", "options"), [(web, ONE), (after, TWO)], ids=["another generator", "other options"]
)
def test_a_deleted_file_another_run_recorded_stays_deleted(
    tmp_path: Path, other: Generator[Options], options: Options
) -> None:
    project = Project(tmp_path)
    project.run(before, options=ONE)
    (tmp_path / "a.txt").unlink()
    result = project.run(other, options=options)
    assert "a.txt" not in result.changed_paths
    assert result.warnings == (
        "skipped a.txt, deleted by hand. Run with --restore to create it again.",
    )
    assert project.run(other, options=options).warnings == ()
    assert not (tmp_path / "a.txt").exists()

    project.run(other, options=options, restore=True)
    assert (tmp_path / "a.txt").exists()
    (run,) = loads(project.read(MANIFEST_PATH)).files["a.txt"].runs  # still the other run's
    assert (run.generator, dict(run.options)) == ("gen", {"title": "one"})
