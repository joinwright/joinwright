import sys
import types
from collections.abc import Callable
from pathlib import Path

import pytest

import joinwright
from joinwright import Context, Generator, NoOptions, Plan, _builtins, generator, ops
from joinwright._discovery import Found, Source
from joinwright._runner import run_found
from joinwright._workspace import Workspace
from joinwright.errors import (
    ConflictError,
    GeneratorFailedError,
    GeneratorNotFoundError,
    OptionsError,
)
from tests.conftest import write_local

GREETING = '''
from dataclasses import dataclass, field

from joinwright import Context, Operation, generator, ops


@dataclass
class Options:
    who: str = field(metadata={"help": "Who to greet."})
    shout: bool = False


@generator("greeting", options=Options)
def greeting(opts: Options, ctx: Context) -> list[Operation]:
    """Write a greeting."""
    who = opts.who.upper() if opts.shout else opts.who
    seen = ctx.read("names.txt") or ""
    return [ops.Render("greeting.txt.j2", "greeting.txt", who=who, seen=seen.split())]
'''


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(_builtins, "GENERATORS", [])
    write_local(tmp_path, "greeting.py", GREETING)
    templates = tmp_path / ".joinwright" / "generators" / "templates"
    templates.mkdir()
    (templates / "greeting.txt.j2").write_text(
        "Hello {{ who }}!\n{% for name in seen %}\nAlso hello {{ name }}.\n{% endfor %}\n"
    )
    (tmp_path / "names.txt").write_text("Grace\r\nLinus\r\n")
    return tmp_path


def test_run_dry_run_then_apply_then_rerun(project: Path) -> None:
    preview = joinwright.run("greeting", project=project, options={"who": "Ada"}, dry_run=True)
    assert preview.dry_run
    assert not (project / "greeting.txt").exists()
    assert preview.diff == (
        "--- /dev/null\n+++ b/greeting.txt\n@@ -0,0 +1,3 @@\n"
        "+Hello Ada!\n+Also hello Grace.\n+Also hello Linus.\n"
    )
    assert preview.warnings == ()

    applied = joinwright.run("greeting", project=project, options={"who": "Ada"}, dry_run=False)
    assert applied.changes == preview.changes
    assert (
        project / "greeting.txt"
    ).read_text() == "Hello Ada!\nAlso hello Grace.\nAlso hello Linus.\n"

    rerun = joinwright.run("greeting", project=project, options={"who": "Ada"}, dry_run=False)
    assert not rerun.has_changes


def test_run_defaults_to_the_current_directory(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(project)
    result = joinwright.run("greeting", options={"who": "Ada", "shout": True}, dry_run=True)
    assert "+Hello ADA!\n" in result.diff


def test_options_can_be_an_instance(project: Path) -> None:
    found = joinwright._discovery.discover(project).get("greeting")
    options = found.generator.options(who="Ada")
    result = joinwright.run("greeting", project=project, options=options, dry_run=True)
    assert "+Hello Ada!\n" in result.diff


def test_invalid_options(project: Path) -> None:
    with pytest.raises(OptionsError, match=r"generator 'greeting' needs a value for: 'who'"):
        joinwright.run("greeting", project=project, dry_run=True)
    with pytest.raises(OptionsError, match=r"has no option 'whom'"):
        joinwright.run("greeting", project=project, options={"whom": "x"}, dry_run=True)


def test_unknown_generator(project: Path) -> None:
    with pytest.raises(GeneratorNotFoundError, match=r"Did you mean 'greeting'\?"):
        joinwright.run("greting", project=project, dry_run=True)


def test_local_generators_can_be_skipped(project: Path) -> None:
    with pytest.raises(GeneratorNotFoundError):
        joinwright.run("greeting", project=project, options={"who": "a"}, dry_run=True, local=False)


def test_unexpected_errors_in_a_generator_are_wrapped(project: Path) -> None:
    write_local(
        project,
        "broken.py",
        """
        from joinwright import generator


        @generator("broken")
        def broken(opts, ctx):
            return {}["version"]
        """,
    )
    with pytest.raises(
        GeneratorFailedError, match=r"^generator 'broken' failed: KeyError: 'version'$"
    ) as exc:
        joinwright.run("broken", project=project, dry_run=True)
    assert exc.value.generator == "broken"
    assert isinstance(exc.value.__cause__, KeyError)
    assert exc.value.location == ".joinwright/generators/broken.py, line 7, in broken"


def _failing(opts: NoOptions, ctx: Context) -> Plan:
    missing: dict[str, str] = {}
    return Plan([ops.CreateFile("x", missing["version"])])


def _run_failing(project: Path, function: Callable[..., Plan]) -> GeneratorFailedError:
    found = Found(generator("failing")(function), Source("builtin"))
    with pytest.raises(GeneratorFailedError) as exc:
        run_found(found, Workspace(project), options=None, dry_run=True)
    return exc.value


def test_failure_location_outside_the_project_is_absolute(tmp_path: Path) -> None:
    error = _run_failing(tmp_path, _failing)
    assert error.location is not None
    assert error.location.startswith(f"{Path(__file__).resolve()}, line ")
    assert error.location.endswith(", in _failing")


def test_failure_location_needs_the_generators_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_file(opts: NoOptions, ctx: Context) -> Plan:
        raise KeyError("x")

    module = types.ModuleType("jw_test_runner_no_file")  # e.g. defined in a REPL
    monkeypatch.setitem(sys.modules, module.__name__, module)
    no_file.__module__ = module.__name__
    assert _run_failing(tmp_path, no_file).location is None

    other = types.ModuleType("jw_test_runner_other_file")  # the code isn't in its file
    other.__file__ = str(tmp_path / "other.py")
    monkeypatch.setitem(sys.modules, other.__name__, other)
    no_file.__module__ = other.__name__
    assert _run_failing(tmp_path, no_file).location is None


def test_joinwright_errors_from_a_generator_pass_through(project: Path) -> None:
    write_local(
        project,
        "bad_path.py",
        """
        from joinwright import generator, ops


        @generator("bad-path")
        def bad_path(opts, ctx):
            return [ops.CreateFile("../outside.txt", "")]
        """,
    )
    with pytest.raises(joinwright.errors.InvalidPathError):
        joinwright.run("bad-path", project=project, dry_run=True)


def test_plan_errors_write_nothing(project: Path) -> None:
    (project / "greeting.txt").write_text("hand written\n")
    with pytest.raises(ConflictError):
        joinwright.run("greeting", project=project, options={"who": "Ada"}, dry_run=False)
    assert (project / "greeting.txt").read_text() == "hand written\n"


def test_result_warns_when_the_generator_replaces_another(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def builtin(opts: NoOptions, ctx: joinwright.Context) -> joinwright.Plan:
        return joinwright.Plan([])

    gen: Generator[NoOptions] = joinwright.generator("greeting")(builtin)
    monkeypatch.setattr(_builtins, "GENERATORS", [gen])
    result = joinwright.run("greeting", project=project, options={"who": "Ada"}, dry_run=True)
    assert result.warnings == (
        "running 'greeting' from .joinwright/generators/greeting.py,"
        " which replaces the built-in one.",
    )


def test_missing_project_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(joinwright.JoinwrightError, match=r"does not exist"):
        joinwright.run("greeting", project=tmp_path / "missing", dry_run=True)


def test_a_generator_that_exits(project: Path) -> None:
    def leave(opts: NoOptions, ctx: Context) -> Plan:
        sys.exit(3)

    error = _run_failing(project, leave)
    assert str(error) == "generator 'failing' failed: SystemExit: 3"


@pytest.mark.parametrize(
    ("leave", "message"),
    [
        ("sys.exit(3)", "SystemExit: 3"),
        ("sys.exit()", "SystemExit"),
        ('{}["version"]', "KeyError: 'version'"),
    ],
)
def test_an_options_class_that_fails(project: Path, leave: str, message: str) -> None:
    write_local(
        project,
        "g.py",
        f"""
        import sys
        from dataclasses import dataclass

        from joinwright import generator


        @dataclass
        class Options:
            name: str = "x"

            def __post_init__(self):
                if self.name == "bad":
                    {leave}


        @generator("g", options=Options)
        def g(opts, ctx):
            return []
        """,
    )
    with pytest.raises(GeneratorFailedError) as exc_info:
        joinwright.run("g", project=project, options={"name": "bad"}, dry_run=True)
    assert str(exc_info.value) == f"generator 'g' failed: {message}"
    assert exc_info.value.location == ".joinwright/generators/g.py, line 14, in __post_init__"
