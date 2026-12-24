"""``joinwright regenerate`` and ``joinwright forget`` (ADR-0031)."""

import json
import re
import shlex
import shutil
import sys
from pathlib import Path

import click
import pytest

from joinwright._cli import main, regenerate_command
from joinwright._manifest import MANIFEST_PATH, Manifest, hash_text, loads
from joinwright._status import status
from joinwright._workspace import Workspace

from .conftest import no_longer_generated, write_local

MANIFESTS = Path(__file__).parent / "manifests"
PYPROJECT = '[project]\nname = "x"\nversion = "0"\n'

HEADER = """\
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from joinwright import Context, Plan, generator, ops
from joinwright.anchors import Module, Variable

"""

DEMO = """
@dataclass
class DemoOptions:
    strict: bool = False


@generator("demo", options=DemoOptions, identity=())
def demo(opts: DemoOptions, ctx: Context) -> Plan:
    plan = [
        ops.SetKey("pyproject.toml", "tool.mypy.strict", opts.strict),
        ops.CreateFile("check.sh", f"echo strict={opts.strict}\\n"),
    ]
    if opts.strict:
        plan.append(ops.CreateFile("strict.txt", "on\\n"))
    return Plan(plan)
"""

ROUTE = """
@dataclass
class RouteOptions:
    name: str
    size: int = 1


@generator("route", options=RouteOptions, identity=("name",))
def route(opts: RouteOptions, ctx: Context) -> Plan:
    return Plan(
        [
            ops.CreateFile(f"{opts.name}.txt", f"{opts.size}\\n"),
            ops.CreateFile("last.txt", f"{opts.name}\\n"),
            ops.SetKey("pyproject.toml", "tool.routes.last", opts.name),
        ]
    )
"""

INDEX = """
@generator("index", identity=())
def index(opts, ctx: Context) -> Plan:
    names = [path for path in ctx.glob("*.txt") if path != "index.md"]
    return Plan([ops.CreateFile("index.md", "\\n".join(names) + "\\n")])
"""


class Cli:
    """A project in the current directory, and the command line run in it."""

    def __init__(self, root: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.root = root
        self._capsys = capsys

    def generator(self, source: str, name: str = "gen") -> None:
        write_local(self.root, f"{name}.py", HEADER + source)

    def __call__(self, command: str, code: int = 0) -> str:
        """Run ``joinwright command``; returns stdout and stderr, one after the other."""
        self._capsys.readouterr()
        actual = main(shlex.split(command))
        out, err = self._capsys.readouterr()
        assert actual == code, out + err
        return out + err

    def read(self, path: str) -> str:
        return (self.root / path).read_text(encoding="utf-8")

    def write(self, path: str, text: str) -> None:
        (self.root / path).write_text(text, encoding="utf-8")

    def files(self) -> dict[str, str]:
        """Every file, the manifest included, except the generators."""
        return {
            path.relative_to(self.root).as_posix(): path.read_text(encoding="utf-8")
            for path in sorted(self.root.rglob("*"))
            if path.is_file() and "generators" not in path.parts
        }

    def manifest(self) -> Manifest:
        return loads(self.read(MANIFEST_PATH))

    def runs(self) -> set[str]:
        recorded = self.manifest()
        keys = {run for record in recorded.files.values() for run in record.runs}
        return {run.describe() for run in keys | {edit.run for edit in recorded.edits}}

    def states(self) -> set[str]:
        return {entry.state for entry in status(self.root) or ()}


@pytest.fixture
def cli(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> Cli:
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    monkeypatch.setenv("NO_COLOR", "1")
    (project / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    return Cli(project, capsys)


def assert_nothing_to_do(cli: Cli, command: str = "regenerate") -> None:
    before = cli.files()
    output = cli(command)
    assert "Nothing to change; the project is already up to date." in output
    assert "Warning" not in output
    assert cli.files() == before


# --- repeating every run -----------------------------------------------------------------


def test_an_upgrade_updates_every_run(cli: Cli) -> None:
    cli.generator(ROUTE)
    cli("run route --name users")
    cli("run route --name invoices --size 2")
    assert_nothing_to_do(cli)
    cli.generator(ROUTE.replace('f"{opts.size}\\n"', 'f"size {opts.size}\\n"'))
    before = cli.files()
    dry = cli("regenerate --dry-run")
    assert "+size 1" in dry
    assert (
        "Dry run: would repeat 2 runs and modify 2 files (invoices.txt, users.txt)."
        " Nothing was written." in dry
    )
    assert cli.files() == before
    assert cli("regenerate") == (
        "modified invoices.txt\nmodified users.txt\n"
        "route --name invoices --size 2   1 file\nroute --name users               1 file\n\n\n"
        "Repeated 2 runs and modified 2 files. Updated .joinwright/manifest.toml.\n"
    )
    assert cli.read("users.txt") == "size 1\n"
    assert cli.read("invoices.txt") == "size 2\n"
    assert cli.states() == {"ok"}
    assert_nothing_to_do(cli)


def test_runs_that_disagree_leave_what_the_other_one_holds(cli: Cli) -> None:
    cli.generator(ROUTE)
    for name in ("users", "invoices", "users"):
        cli(f"run route --name {name}")
        assert_nothing_to_do(cli)
        assert cli.read("last.txt") == f"{name}\n"
    # an upgrade that changes the shared outputs too
    cli.generator(ROUTE.replace('f"{opts.name}\\n"', 'f"last: {opts.name}\\n"'))
    output = cli("regenerate")
    assert "Warning" not in output
    assert "1 other run: nothing to change" in output
    assert cli.read("last.txt") == "last: users\n"
    assert_nothing_to_do(cli)


def test_repeating_only_the_run_that_holds_nothing_leaves_the_value(cli: Cli) -> None:
    cli.generator(ROUTE)
    cli("run route --name users")
    cli("run route --name invoices")
    assert_nothing_to_do(cli, "regenerate route --name users")
    assert cli.read("last.txt") == "invoices\n"


def test_the_same_result_as_by_hand_with_a_generator_that_globs(
    cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # "app" creates a file that "index" looks for
    app = """
@generator("app", identity=())
def app(opts, ctx: Context) -> Plan:
    return Plan([ops.CreateFile("one.txt", "1\\n")])
"""
    cli.generator(app, "app")
    cli.generator(INDEX, "index")
    cli("run app")
    cli("run index")
    more = app.replace('"1\\n")', '"1\\n"), ops.CreateFile("two.txt", "2\\n")')
    cli.generator(more, "app")
    by_hand = tmp_path / "by-hand"
    shutil.copytree(cli.root, by_hand)
    cli("regenerate")
    together = cli.files()
    assert cli.read("index.md") == "one.txt\ntwo.txt\n"
    monkeypatch.chdir(by_hand)
    cli.root = by_hand
    cli("run app")
    cli("run index")
    assert cli.files() == together


def test_a_failed_run_writes_nothing_and_every_problem_is_listed(cli: Cli) -> None:
    cli.generator(ROUTE, "route")
    cli.generator(DEMO, "demo")
    cli.generator(INDEX, "index")
    cli("run route --name users")
    cli("run demo")
    cli("run index")
    cli.generator(ROUTE.replace('f"{opts.size}\\n"', 'f"size {opts.size}\\n"'), "route")
    cli.generator(DEMO.replace("echo", "exec"), "demo")
    cli.write("check.sh", "mine\n")
    before = cli.files()
    output = cli("regenerate", code=3)
    assert "Error: 1 of 3 recorded runs can't be repeated:\n\n  demo\n" in output
    assert "check.sh" in output
    assert "To repeat only the runs of other generators, use" in output
    assert output.count("Nothing was written.") == 1
    assert cli.files() == before
    (cli.root / ".joinwright/generators/index.py").unlink()
    output = cli("regenerate", code=1)
    assert "2 of 3 recorded runs can't be repeated" in output
    assert "joinwright forget index" in output
    assert cli.files() == before
    assert "exec strict=False" in cli("regenerate --overwrite --dry-run demo")


def test_changing_one_option(cli: Cli) -> None:
    cli.generator(DEMO)
    cli("run demo")
    output = cli("regenerate demo --strict")
    assert "demo --strict   3 files (was: demo)\n" in output
    assert "Repeated 1 run. Created 1 file and modified 2 files." in output
    assert "Warning" not in output
    assert cli.runs() == {"demo --strict"}
    assert_nothing_to_do(cli, "regenerate demo --strict")
    assert no_longer_generated("demo", "strict.txt") in cli("regenerate demo --no-strict")


def test_an_option_that_chooses_no_run_stops_it(cli: Cli) -> None:
    cli.generator(ROUTE)
    for name in ("users", "invoices"):
        cli(f"run route --name {name}")
    output = cli("regenerate route --size 2", code=2)
    assert (
        "Error: Generator 'route' has 2 recorded runs, and --size could be for any of them."
        " Add --name to say which:\n  route --name invoices\n  route --name users\n"
    ) in output
    output = cli("regenerate route --name nope", code=2)
    assert "no recorded run of route has --name nope" in output.replace("No", "no")
    assert "joinwright run route" in output
    cli("regenerate route --name users --size 2")
    assert cli.read("users.txt") == "2\n"
    assert cli.runs() == {"route --name users --size 2", "route --name invoices"}


def test_a_change_takes_a_shared_value_over(cli: Cli) -> None:
    """A changed option is a new wish, so ADR-0030's rules apply, as for ``run``."""
    source = ROUTE.replace('"tool.routes.last", opts.name', '"tool.routes.last", opts.size')
    cli.generator(source.replace('f"{opts.name}\\n"', '"same\\n"'))
    cli("run route --name users --size 3")
    cli("run route --name invoices --size 4")
    output = cli("regenerate route --name users --size 5")
    assert (
        "Warning: updated tool.routes.last in pyproject.toml, last set by"
        " route --name invoices --size 4.\n"
    ) in output
    assert "last = 5" in cli.read("pyproject.toml")
    assert_nothing_to_do(cli)


# --- without identity --------------------------------------------------------------------

UNDECLARED = ROUTE.replace(', identity=("name",)', "")


def test_without_identity_flags_repeat_or_change_a_run(cli: Cli) -> None:
    cli.generator(UNDECLARED)
    cli("run route --name users")
    cli("regenerate route --name members")  # the only recorded run
    assert cli.runs() == {"route --name members"}
    assert cli.read("last.txt") == "members\n"
    cli("run route --name users --overwrite")
    assert_nothing_to_do(cli, "regenerate route --name users")
    before = cli.files()
    output = cli("regenerate route --size 2", code=2)
    assert "Generator 'route' has 2 recorded runs, and doesn't say" in output
    assert cli.files() == before


SAME = """
@dataclass
class Options:
    name: str


@generator("same", options=Options)
def same(opts: Options, ctx: Context) -> Plan:
    return Plan(
        [ops.CreateFile(f"{opts.name}.txt", "x\\n"), ops.SetKey("pyproject.toml", "tool.v", 1)]
    )
"""


def test_an_upgrade_changes_a_value_that_two_runs_hold(cli: Cli) -> None:
    cli.generator(SAME)
    cli("run same --name a")
    cli("run same --name b")
    cli.generator(SAME.replace('"tool.v", 1', '"tool.v", 2'))
    output = cli("run same --name a", code=3)
    assert "'joinwright regenerate same' updates every run of it" in output
    output = cli("regenerate same")
    assert "Warning" not in output
    assert "v = 2" in cli.read("pyproject.toml")
    assert {edit.run.describe() for edit in cli.manifest().edits} == {
        "same --name a",
        "same --name b",
    }
    assert_nothing_to_do(cli)


def test_holders_that_come_to_disagree(cli: Cli) -> None:
    for identity in ("", ', identity=("name",)'):
        source = SAME.replace("options=Options", f"options=Options{identity}")
        cli.write("pyproject.toml", PYPROJECT)
        shutil.rmtree(cli.root / ".joinwright", ignore_errors=True)
        cli.generator(source)
        cli("run same --name a")
        cli("run same --name b")
        cli.generator(source.replace('"tool.v", 1', '"tool.v", opts.name'))
        if identity:
            assert "last set by same --name a." in cli("regenerate")
        else:
            before = cli.files()
            output = cli("regenerate", code=3)
            assert "Two recorded runs want something different here" in output
            assert cli.files() == before
            assert "last set by same --name a." in cli("regenerate --overwrite")
        assert 'v = "b"' in cli.read("pyproject.toml")
        assert_nothing_to_do(cli)
        assert_nothing_to_do(cli, "regenerate --overwrite")


def test_a_value_goes_to_the_other_run_when_its_holder_stops_making_it(cli: Cli) -> None:
    source = ROUTE.replace(
        "    return Plan(",
        "    if opts.name in STOPPED:\n"
        "        return Plan([ops.CreateFile(f'{opts.name}.txt', '')])\n"
        "    return Plan(",
    )
    cli.generator("STOPPED = ()\n" + source)
    cli("run route --name a")
    cli("run route --name b")  # b holds both, and a comes first
    cli.generator("STOPPED = ('b',)\n" + source)
    output = cli("regenerate")
    assert "no longer generates" not in output
    assert cli.read("last.txt") == "a\n"
    assert 'last = "a"' in cli.read("pyproject.toml")
    assert_nothing_to_do(cli)


# --- order ---------------------------------------------------------------------------------

EDITORS = """
def make(own: str, other: str) -> Plan:
    return Plan(
        [
            ops.CreateFile(f"{own}.py", f"ITEMS = ['{own} V1']\\n"),
            ops.InsertInto(f"{other}.py", Module(), f"{own} = 1", position="end"),
        ]
    )


@generator("alpha", identity=())
def alpha(opts, ctx: Context) -> Plan:
    return make("alpha", "beta")


@generator("beta", identity=())
def beta(opts, ctx: Context) -> Plan:
    return make("beta", "alpha")
"""


def assert_both(cli: Cli, version: str) -> None:
    for own, other in (("alpha", "beta"), ("beta", "alpha")):
        assert cli.read(f"{own}.py") == f"ITEMS = ['{own} {version}']\n{other} = 1\n"


def test_two_runs_that_edit_each_others_file(cli: Cli) -> None:
    cli.generator(EDITORS)
    cli.write("beta.py", "ITEMS = ['beta V1']\n")
    cli("run alpha")
    cli.write("beta.py", "ITEMS = ['beta V1']\n")
    cli("run beta")
    cli("regenerate --restore --overwrite")
    assert_both(cli, "V1")
    cli.generator(EDITORS.replace("V1", "V2"))
    output = cli("regenerate", code=3)
    assert "edits this file as well" in output
    assert "CreateOnce" in output
    before = cli.files()
    results = []
    for _ in range(2):
        for path, text in before.items():
            cli.write(path, text)
        cli("regenerate --overwrite")
        results.append(cli.files())
        assert_both(cli, "V2")
    assert results[0] == results[1]


def test_edits_to_a_replaced_file_are_made_again(cli: Cli) -> None:
    source = """
@generator("zapp", identity=())
def zapp(opts, ctx: Context) -> Plan:
    return Plan([ops.CreateFile("app.py", "ROUTES = []  # V1\\n")])


@generator("add", identity=())
def add(opts, ctx: Context) -> Plan:
    return Plan([ops.AppendToList("app.py", Variable("ROUTES"), "'add'")])
"""
    cli.generator(source)
    cli("run zapp")
    cli("run add")
    assert "app.py" in cli("regenerate zapp", code=3)
    cli.generator(source.replace("V1", "V2"))
    output = cli("regenerate", code=3)
    assert "add edits this file as well." in output
    output = cli("regenerate --overwrite")
    assert "removed by hand" not in output
    assert cli.read("app.py") == "ROUTES = ['add']  # V2\n"


def test_edits_are_made_again_in_a_file_that_didnt_parse(cli: Cli) -> None:
    source = """
@generator("app", identity=())
def app(opts, ctx: Context) -> Plan:
    return Plan([ops.CreateFile("app.py", "ROUTES = []\\n")])


@generator("new", identity=())
def new(opts, ctx: Context) -> Plan:
    return Plan([ops.AppendToList("app.py", Variable("ROUTES"), "'new'")])
"""
    cli.generator(source)
    cli("run app")
    cli("run new")
    cli.write("app.py", "ROUTES = [\n")
    assert "removed by hand" not in cli("regenerate --overwrite")
    assert cli.read("app.py") == "ROUTES = ['new']\n"


def test_an_edit_removed_by_hand_stays_removed(cli: Cli) -> None:
    cli.generator(DEMO)
    cli("run demo")
    cli.write("pyproject.toml", PYPROJECT)
    assert "skipped an edit removed by hand" in cli("regenerate").lower()
    assert_nothing_to_do(cli)
    assert "strict = false" not in cli.read("pyproject.toml")
    cli("regenerate --restore")
    assert "strict = false" in cli.read("pyproject.toml")


@pytest.mark.parametrize("before", [True, False])
def test_a_file_that_its_holder_stopped_making_and_someone_removed(cli: Cli, before: bool) -> None:
    source = """
@generator("aa", identity=())
def aa(opts, ctx: Context) -> Plan:
    return Plan([ops.CreateFile("own.txt", "x\\n"), ops.CreateFile("last.txt", "aa\\n")])


@generator("bb", identity=())
def bb(opts, ctx: Context) -> Plan:
    name = "other.txt" if STOPPED else "last.txt"
    return Plan([ops.CreateFile(name, "bb\\n")])
"""
    cli.generator("STOPPED = False\n" + source)
    cli("run aa")
    cli("run bb --overwrite")
    cli.generator("STOPPED = True\n" + source)
    if before:
        (cli.root / "last.txt").unlink()
    cli("regenerate bb")
    if not before:  # it's marked, and then deleted
        (cli.root / "last.txt").unlink()
    cli("regenerate")
    assert cli.read("last.txt") == "aa\n"
    assert_nothing_to_do(cli)


# --- runs that can't be repeated -------------------------------------------------------------


def test_a_generator_that_isnt_there(cli: Cli) -> None:
    cli.generator(DEMO, "demo")
    cli.generator(ROUTE, "route")
    cli("run demo")
    cli("run route --name users")
    (cli.root / ".joinwright/generators/route.py").unlink()
    before = cli.files()
    output = cli("regenerate", code=1)
    assert (
        "  route --name users\n"
        "    No generator named 'route'.\n"
        "    Install the package it came from, or remove what the run made:\n"
        "    joinwright forget --prune route --name users\n"
        "    Or drop only its record, and keep the files. joinwright can't remove them after"
        " that:\n"
        "    joinwright forget route --name users\n"
    ) in output
    assert "the recorded run can't" in cli("regenerate route", code=1).replace("The", "the")
    assert "run without --no-local" in cli("regenerate --no-local", code=1)
    assert "run without --no-local" in cli("regenerate --no-local demo", code=1)
    assert cli("forget route --name users") == (
        "Forgot route --name users: 2 files and 1 edit are no longer recorded."
        " The files weren't changed.\n"
    )
    after = cli.files()
    assert before.pop(MANIFEST_PATH) != after.pop(MANIFEST_PATH)
    assert after == before
    assert_nothing_to_do(cli)
    assert "Run 'joinwright list'" in cli("regenerate route", code=2)


def test_an_option_that_is_gone(cli: Cli) -> None:
    cli.generator(ROUTE)
    cli("run route --name users --size 2")
    renamed = ROUTE.replace("size", "length")
    cli.generator(renamed)
    output = cli("regenerate", code=1)
    assert "has no option 'size'. Its options: name, length." in output
    assert "and that replaces it:\n    joinwright run route …" in output
    assert "has no option 'size'" in cli("regenerate route --length 3", code=1)
    cli("run route --name users --length 2")
    assert_nothing_to_do(cli)


def test_an_option_that_is_gone_without_identity(cli: Cli) -> None:
    cli.generator(UNDECLARED)
    cli("run route --name users --size 2")
    cli.generator(UNDECLARED.replace("size", "length"))
    assert "Then drop the old run" in cli("regenerate", code=1)
    cli("run route --name users --length 2")
    cli("forget route --name users --size 2")
    assert_nothing_to_do(cli)


def test_an_identity_option_that_is_renamed(cli: Cli) -> None:
    cli.generator(ROUTE)
    cli("run route --name users")
    cli.generator(
        ROUTE.replace("name: str", "title: str")
        .replace("opts.name", "opts.title")
        .replace('("name",)', '("title",)')
    )
    assert "joinwright forget route --name users" in cli("regenerate", code=1)


def test_a_value_that_isnt_valid_any_more(cli: Cli) -> None:
    cli.generator(ROUTE)
    cli("run route --name users --size 2")
    cli.generator(ROUTE.replace("size: int = 1", 'size: str = "s"'))
    output = cli("regenerate", code=1)
    assert "option 'size' of generator 'route' must be a str" in output.replace("Option", "option")
    assert "and that replaces it" in output
    cli.generator(ROUTE.replace("name: str", "name: int"))
    assert "joinwright forget route --name users --size 2" in cli("regenerate", code=1)


@pytest.mark.parametrize("source", [ROUTE, UNDECLARED])
def test_a_new_required_option(cli: Cli, source: str) -> None:
    cli.generator(source)
    cli("run route --name users")
    new = source.replace("    name: str\n", "    name: str\n    owner: str\n")
    cli.generator(new)
    output = cli("regenerate", code=1)
    named = " --name users" if source is ROUTE else ""
    assert f"Add it: joinwright regenerate route{named} --owner …\n" in output
    assert "--owner …" in cli("regenerate route --size 2", code=1)
    cli(f"regenerate route{named} --owner me")
    assert cli.runs() == {"route --name users --owner me"}


def test_a_new_required_option_that_no_flag_can_add(cli: Cli) -> None:
    cli.generator(UNDECLARED)
    cli("run route --name users")
    cli("run route --name invoices --overwrite")
    cli.generator(UNDECLARED.replace("    name: str\n", "    name: str\n    owner: str\n"))
    output = cli("regenerate", code=1)
    assert "Add it" not in output
    assert "joinwright forget route --name users" in output


@pytest.mark.parametrize(
    ("identity", "said"),
    [
        ("()", "'demo' has one setup per project, but 2 runs of it are recorded"),
        ('("level",)', "these runs are one setup of 'demo', as --level is the same"),
        ('("level", "size")', "these runs are one setup of 'demo', as --level and --size are the"),
    ],
)
def test_several_runs_of_one_setup(cli: Cli, identity: str, said: str) -> None:
    source = DEMO.replace(
        "strict: bool = False", "strict: bool = False\n    level: int = 1\n    size: int = 1"
    )
    cli.generator(source.replace(", identity=()", ""))
    cli("run demo")
    cli("run demo --strict --overwrite")
    text = cli.read(MANIFEST_PATH)
    assert "demo" in text
    cli.write(MANIFEST_PATH, text.replace("runs = [{", 'runs = [{ generator = "demo" }, {', 1))
    cli.generator(source.replace("identity=()", f"identity={identity}"))
    output = cli("regenerate", code=1)
    assert "2 of 2 recorded runs can't be repeated" in output
    assert said in output.replace("These", "these")
    assert "and that replaces both:\n    joinwright run demo …" in output
    assert said in cli("regenerate demo --strict", code=1).replace("These", "these")
    cli("run demo --strict")
    assert_nothing_to_do(cli)


def _old_manifest(cli: Cli, name: str) -> None:
    """Use a manifest that 0.1.0 wrote, with the hash of this file's version of ``check.sh``."""
    text = (MANIFESTS / name).read_text(encoding="utf-8")
    start = text.index("sha256:", text.index('"check.sh"'))
    old = text[start : start + len(hash_text(""))]
    (cli.root / ".joinwright").mkdir(exist_ok=True)
    cli.write(MANIFEST_PATH, text.replace(old, hash_text(cli.read("check.sh"))))


@pytest.mark.parametrize("two", [False, True])
def test_a_manifest_written_by_0_1_0(cli: Cli, two: bool) -> None:
    name = "0.1.0-two-runs.toml" if two else "0.1.0-one-run.toml"
    cli.write("pyproject.toml", f"{PYPROJECT}\n[tool.mypy]\nstrict = {str(two).lower()}\n")
    cli.write("check.sh", f"echo strict={two}\n")
    if two:
        cli.write("strict.txt", "on\n")
    _old_manifest(cli, name)
    files = cli.files()
    cli.generator(DEMO.replace(", identity=()", ""))
    output = cli("regenerate")
    assert "Nothing to change; the project is already up to date." in output
    assert "Warning" not in output
    assert {**cli.files(), MANIFEST_PATH: ""} == {**files, MANIFEST_PATH: ""}
    # In 0.1.0, demo kept a record of the value that demo --strict replaced. Now it has none.
    assert cli.runs() == {"demo --strict" if two else "demo"}
    assert_nothing_to_do(cli)

    _old_manifest(cli, name)
    cli.generator(DEMO)
    if two:
        assert "one setup per project, but 2 runs" in cli("regenerate", code=1)
        cli("run demo --strict")
    assert_nothing_to_do(cli)


def test_runs_with_nothing_left_are_skipped(cli: Cli) -> None:
    source = SAME.replace("options=Options", 'options=Options, identity=("name",)')
    cli.generator(source)
    cli("run same --name a")
    cli.generator(DEMO, "demo")
    cli("run demo")
    cli.generator(
        source.replace('ops.CreateFile(f"{opts.name}.txt", "x\\n"), ', "").replace(
            'ops.SetKey("pyproject.toml", "tool.v", 1)', ""
        )
    )
    assert no_longer_generated("same", "a.txt", "pyproject.toml: tool.v = 1") in cli("regenerate")
    output = cli("regenerate")
    skipped = " Skipped 1 run that no longer makes anything.\n"
    assert output.startswith("Repeated 1 run. Nothing to change;")
    assert output.endswith(skipped)
    assert cli("regenerate same") == f"Nothing to repeat.{skipped}"
    assert "still makes anything" in cli("regenerate same --name a", code=2)


# --- --check (ADR-0035) ------------------------------------------------------------------


def _checked(cli: Cli, command: str) -> str:
    """The output of a check that fails, which writes nothing."""
    before = cli.files()
    output = cli(command, code=1)
    assert cli.files() == before
    return output


def test_check_fails_for_a_file_that_would_change(cli: Cli) -> None:
    cli.generator(DEMO)
    cli("run demo")
    assert_nothing_to_do(cli, "regenerate --check")
    cli.generator(DEMO.replace("echo strict", "echo very strict"))
    assert _checked(cli, "regenerate --check") == (
        "would modify check.sh\n"  # to stdout
        "demo   1 file\n\n\n"
        "1 file isn't what its generators make now. Run 'joinwright regenerate' to update it.\n"
    )
    cli("regenerate")
    assert_nothing_to_do(cli, "regenerate --check demo")


def test_check_fails_for_what_is_no_longer_generated_until_a_run_noted_it(cli: Cli) -> None:
    cli.generator(DEMO)
    cli("run demo --strict")
    cli.generator(DEMO.replace("if opts.strict:", "if False:"))
    assert _checked(cli, "regenerate --check") == (
        "demo no longer generates this, and it's still in the project:\n"
        "  strict.txt\n\n"
        "Run 'joinwright regenerate' to record that, and 'joinwright prune' to remove it.\n"
    )
    cli("regenerate")
    assert_nothing_to_do(cli, "regenerate --check")


def test_check_with_both_and_with_warnings(cli: Cli) -> None:
    cli.generator(DEMO)
    cli("run demo --strict")
    (cli.root / "check.sh").unlink()
    source = DEMO.replace("if opts.strict:", "if False:").replace("mypy.strict", "mypy.check")
    cli.generator(source.replace("strict.txt", "x"))
    output = _checked(cli, "regenerate --check demo")
    assert "Warning: skipped check.sh, deleted by hand." in output
    assert "Warning: demo no longer" not in output
    assert output.endswith(
        "demo no longer generates these, and they're still in the project:\n"
        "  strict.txt\n"
        "  pyproject.toml: tool.mypy.strict = true\n\n"
        "1 file isn't what its generators make now. Run 'joinwright regenerate demo' to update it,"
        " and 'joinwright prune' to remove what's no longer generated.\n"
    )
    output = _checked(cli, "regenerate --check --restore")
    assert output.startswith("would create check.sh\nwould modify pyproject.toml\n")
    assert "2 files aren't what their generators make now." in output
    assert "to update them, and" in output


def test_check_with_hand_edits(cli: Cli) -> None:
    cli.generator(DEMO)
    cli("run demo")
    cli.write("check.sh", "mine\n")
    assert "changed by hand" in cli("regenerate --check", code=3)  # as without --check
    assert "1 file kept as changed by hand" in cli("regenerate --check --keep")


def test_check_goes_before_the_generator_and_doesnt_clash_with_its_options(cli: Cli) -> None:
    cli.generator(DEMO.replace("strict", "check"))
    cli("run demo --check")
    assert_nothing_to_do(cli, "regenerate --check demo")
    assert_nothing_to_do(cli, "regenerate demo --check")  # the generator's own
    assert "'joinwright regenerate demo --no-check'" in _checked(
        cli, "regenerate --check demo --no-check"
    )
    cli("regenerate demo --no-check")
    assert "'joinwright regenerate demo --check'" in _checked(
        cli, "regenerate --check demo --check"
    )
    for command in ("regenerate --check --dry-run", "regenerate --check demo --dry-run"):
        assert "--check and --dry-run can't be used together." in cli(command, code=2)


@pytest.mark.parametrize(
    "args",
    [
        "--keep",
        "--overwrite",
        "--restore --keep",
        "--keep demo --strict",
        "demo --no-strict --overwrite",
        "--project '../a b' --overwrite",
        "demo --project='../a b' --overwrite --strict",
    ],
)
def test_the_command_that_check_suggests_does_what_was_checked(cli: Cli, args: str) -> None:
    cli.generator(DEMO)
    cli("run demo --strict")
    cli.write("strict.txt", "mine\n")
    (cli.root / "check.sh").unlink()
    cli.generator(DEMO.replace("mypy.strict", "mypy.check").replace('"on', '"now on'))
    shutil.copytree(cli.root, cli.root.parent / "a b")
    found = _checked(cli, f"regenerate --check {args}")
    commands = re.findall(r"'(joinwright .*?)'(?= to (?:update|remove))", found)
    assert [shlex.split(command)[1:] for command in commands] == [
        ["regenerate", *shlex.split(args)],
        ["prune", *(["--project", "../a b"] if "a b" in args else [])],
    ]
    for command in commands:
        cli(command.removeprefix("joinwright "))
    assert "Checked 1 run." in cli(f"regenerate --check {args}")


def test_check_suggests_a_changed_option(cli: Cli) -> None:
    cli.generator(
        DEMO.replace('"echo strict={opts.strict}\\n"', '"echo\\n"').replace("opts.strict)", "1)")
    )
    cli("run demo --strict")
    found = _checked(cli, "regenerate --check demo --no-strict")
    assert "Run 'joinwright regenerate demo --no-strict' to record that" in found
    cli("regenerate demo --no-strict")
    assert_nothing_to_do(cli, "regenerate --check demo --no-strict")


def test_check_with_nothing_recorded(cli: Cli) -> None:
    assert "Nothing to repeat" in cli("regenerate --check")


# --- files that change during a run (ADR-0036) ---------------------------------------------


@pytest.mark.parametrize("path", ["pyproject.toml", MANIFEST_PATH])
@pytest.mark.parametrize(
    "command", ["run demo --strict", "regenerate demo --strict", "prune", "forget --prune demo"]
)
def test_a_file_that_changes_during_a_run(
    cli: Cli, monkeypatch: pytest.MonkeyPatch, command: str, path: str
) -> None:
    cli.generator(DEMO)
    cli("run demo")
    if command == "prune":
        cli.generator(DEMO.replace('"tool.mypy.strict"', '"tool.mypy.check"'))
        cli("regenerate")
    commit = Workspace.commit
    after: dict[str, str] = {}

    def save_first(workspace: Workspace) -> None:
        cli.write(path, cli.read(path) + "# saved in an editor\n")
        after.update(cli.files())
        commit(workspace)

    monkeypatch.setattr(Workspace, "commit", save_first)
    output = cli(command, code=1)
    assert f"Error: {path} changed while joinwright was running.\n" in output
    assert "Nothing was written. Run it again.\n" in output
    assert cli.files() == after


def test_a_file_that_changes_while_the_formatter_runs(cli: Cli) -> None:
    save = "import sys; open('main.py', 'a').write('# mine\\n'); print(sys.stdin.read(), end='')"
    command = json.dumps([sys.executable, "-c", save])
    cli.write("pyproject.toml", f'{PYPROJECT}[tool.joinwright.format]\n"*.py" = {command}\n')
    cli.write("main.py", "x = 1\n")
    cli.generator(
        """
@generator("one", identity=())
def one(opts, ctx: Context) -> Plan:
    return Plan([ops.InsertInto("main.py", Module(), "y = 2")])
"""
    )
    output = cli("run one", code=1)
    assert output.startswith("Error: main.py changed while joinwright was running.\n")
    text = cli.read("main.py")
    assert text.startswith("x = 1\n# mine\n")
    assert "y = 2" not in text
    assert not (cli.root / MANIFEST_PATH).exists()


def test_the_flags_of_run(cli: Cli) -> None:
    cli.generator(DEMO)
    cli("run demo")
    cli("regenerate --keep --overwrite", code=2)
    (cli.root / "check.sh").unlink()
    output = cli("regenerate --project .")
    assert "skipped check.sh, deleted by hand" in output
    assert "created  check.sh" in cli("regenerate --restore --project . demo")
    cli.generator(DEMO.replace("echo", "exec"))
    cli.write("check.sh", "mine\n")
    output = cli("regenerate --keep")
    assert "Repeated 1 run. 1 file kept as changed by hand." in output
    cli.write("pyproject.toml", cli.read("pyproject.toml").replace("false", "true"))
    assert "1 file kept" in cli("regenerate --keep demo --strict")
    assert "exec strict=True" in cli("regenerate demo --overwrite") + cli.read("check.sh")


def test_commands_that_change_nothing(cli: Cli) -> None:
    cli.generator(DEMO, "demo")
    cli.generator(INDEX, "index")
    assert "no runs of 'demo' are recorded" in cli("regenerate demo", code=2).replace("No", "no")
    cli("run demo")
    assert cli("regenerate --dry-run") == "Dry run: would repeat 1 run. Nothing was written.\n"
    assert_nothing_to_do(cli, "regenerate --no-format")
    assert "It has runs of: demo." in cli("forget index", code=2)
    ctx = click.Context(regenerate_command)
    assert regenerate_command.get_command(ctx, "demo") is not None
    assert regenerate_command.get_command(ctx, "nope") is None


def test_a_project_elsewhere(cli: Cli, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cli.generator(DEMO)
    cli("run demo")
    monkeypatch.chdir(tmp_path)
    assert "modified 2 files" in cli("regenerate --project project demo --strict").lower()
    cli.generator(DEMO.replace("echo", "exec"))
    assert "modified 1 file in project." in cli("regenerate demo --project project")
    (cli.root / ".joinwright/generators/gen.py").unlink()
    assert "joinwright forget demo --strict" in cli("regenerate --project project demo", code=1)
    assert "Forgot demo --strict" in cli("forget --project project demo --strict")


def test_the_debug_flag_shows_every_traceback(cli: Cli) -> None:
    cli.generator(DEMO)
    cli("run demo")
    cli.generator(DEMO.replace("    plan = [", "    raise KeyError('oops')\n    plan = ["))
    output = cli("regenerate", code=1)
    assert "KeyError: 'oops'\n      in .joinwright/generators/gen.py, line" in output
    assert "Traceback" not in output
    for command in ("regenerate --debug", "regenerate --debug demo", "regenerate demo --debug"):
        assert "Traceback" in cli(command, code=1)
    assert "Traceback" not in cli("regenerate demo --strict", code=1)


def test_a_generator_that_fails_to_load(cli: Cli) -> None:
    cli.generator(DEMO)
    cli("run demo")
    cli.write(".joinwright/generators/gen.py", "import nothing_like_this\n")
    output = cli("regenerate", code=1)
    assert "It may be defined in a file that failed to load" in output
    assert "forget" not in output


# --- what a generator sees ---------------------------------------------------------------------


def test_the_formatter_is_read_as_earlier_runs_leave_it(cli: Cli) -> None:
    command = '["sh", "-c", "cat; echo \'# formatted\'"]'
    source = """
@generator("a", identity=())
def a(opts, ctx: Context) -> Plan:
    return Plan([ops.SetKey("pyproject.toml", "tool.joinwright.format", FORMAT)])


@generator("b", identity=())
def b(opts, ctx: Context) -> Plan:
    return Plan([ops.CreateFile("b.py", "b = 1\\n")])
"""
    cli.generator('FORMAT = {"*.sh": ["cat"]}\n' + source)
    cli("run a")
    cli("run b")
    cli.generator(f'FORMAT = {{"*.py": {command}}}\n' + source)
    cli("regenerate")
    assert cli.read("b.py") == "b = 1\n# formatted\n"


def test_typed_options_come_back_from_the_manifest(cli: Cli) -> None:
    source = """
class Mode(Enum):
    FAST = "fast"
    SLOW = "slow"


@dataclass
class Options:
    out: Path
    mode: Mode = Mode.FAST
    tags: list[str] = field(default_factory=list)
    ratio: float = 0.5
    note: str | None = None


@generator("typed", options=Options, identity=("out",))
def typed(opts: Options, ctx: Context) -> Plan:
    text = f"{opts.mode.name} {opts.tags} {opts.ratio} {opts.note}\\n"
    return Plan([ops.CreateFile(opts.out.with_suffix(".txt").as_posix(), text)])
"""
    cli.generator(source)
    cli("run typed --out a --mode slow --tags x --tags y --ratio 2 --note 'it is'")
    assert_nothing_to_do(cli)
    cli("regenerate typed --mode fast --tags z")
    assert cli.read("a.txt") == "FAST ['z'] 2.0 it is\n"
    cli.generator(source.replace('SLOW = "slow"', 'LAZY = "lazy"').replace('"fast"', '"quick"', 1))
    assert_nothing_to_do(cli)
    cli("regenerate typed --mode lazy")
    cli.generator(source)
    output = cli("regenerate", code=1)
    assert "must be a Mode member, not str 'lazy'" in output
    assert "No flag takes back --tags or --note once" in cli("regenerate typed --help")


def test_a_changed_default_applies(cli: Cli) -> None:
    cli.generator(ROUTE)
    cli("run route --name users")
    cli("run route --name invoices --size 2")
    cli.generator(ROUTE.replace("size: int = 1", "size: int = 2"))
    output = cli("regenerate")
    assert "0 files (was: route --name invoices --size 2)" in output
    assert cli.runs() == {"route --name users", "route --name invoices"}
    assert cli.read("users.txt") == "2\n"
    assert_nothing_to_do(cli)


# --- forget --------------------------------------------------------------------------------


def test_forgetting_the_run_that_holds_a_shared_value(cli: Cli) -> None:
    cli.generator(ROUTE)
    cli("run route --name users")
    cli("run route --name invoices")
    cli("forget route --name invoices")
    before = cli.files()
    output = cli("regenerate", code=3)
    assert "dropped with 'joinwright forget', --overwrite lets this run have them." in output
    assert cli.files() == before
    cli("regenerate --overwrite")
    assert cli.read("last.txt") == "users\n"
    assert 'last = "users"' in cli.read("pyproject.toml")
    assert_nothing_to_do(cli)


def test_forgetting_a_run_that_shares_everything(cli: Cli) -> None:
    cli.generator(
        ROUTE.replace('f"{opts.name}.txt"', '"all.txt"')
        .replace("opts.name)", '"x")')
        .replace('f"{opts.name}\\n"', '"x\\n"')
    )
    for name in ("a", "b", "c"):
        cli(f"run route --name {name}")
    assert cli("forget route --name a") == (
        "Forgot route --name a: 1 edit is no longer recorded, and 2 files stay recorded for other"
        " runs. The files weren't changed.\n"
    )
    assert "Forgot 2 runs of route: 2 files and 2 edits are no longer" in cli("forget --all route")
    assert "Nothing to repeat" in cli("regenerate")
    assert "No runs of 'route' are recorded in .joinwright/manifest.toml." in cli("forget route", 2)


def test_forget_compares_the_run_as_it_is_printed(cli: Cli) -> None:
    cli.generator(ROUTE)
    cli("run route --name 'two words' --size 2")
    assert "  route --name 'two words' --size 2\n" in cli("forget route --name two", code=2)
    cli("forget --all route --name x", code=2)
    cli("forget route --name='two words' --size 2")
    assert cli.runs() == set()


# --- run and --overwrite ---------------------------------------------------------------------


def test_overwrite_names_the_run_it_takes_over_from(cli: Cli) -> None:
    source = """
@generator("one")
def one(opts, ctx: Context) -> Plan:
    return Plan(OPS("one"))


@generator("two")
def two(opts, ctx: Context) -> Plan:
    return Plan(OPS("two"))


def OPS(name):
    return [
        ops.CreateFile("shared.txt", f"{name}\\n"),
        ops.SetKey("pyproject.toml", "tool.who", name),
        ops.ReplaceRegion("notes.md", "who", f"{name}\\n"),
        ops.InsertInto("app.py", Module(), f"def who():\\n    return '{name}'\\n"),
    ]
"""
    cli.generator(source)
    cli.write("notes.md", "<!-- joinwright:begin who -->\n<!-- joinwright:end who -->\n")
    cli.write("app.py", "")
    cli("run one")
    cli("run two", code=3)
    output = cli("run two --overwrite")
    for what in ("shared.txt, last written by one", "tool.who in pyproject.toml, last set by one"):
        assert f"Warning: updated {what}.\n" in output
    assert output.count(", last set by one.\n") == 3
    assert cli.runs() == {"two"}
    assert "Warning" not in cli("run two --overwrite")


def test_forgetting_a_run_whose_files_others_make_too(cli: Cli) -> None:
    source = SAME.replace(', ops.SetKey("pyproject.toml", "tool.v", 1)', "")
    cli.generator(source.replace('f"{opts.name}.txt"', '"all.txt"'))
    cli("run same --name a")
    cli("run same --name b")
    assert cli("forget same --name a") == (
        "Forgot same --name a: 1 file stays recorded for other runs. The files weren't changed.\n"
    )
