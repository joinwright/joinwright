"""``joinwright new-generator``: scaffold a project-local generator (ADR-0025).

The files are a plan like any other, made by a generator that isn't listed: its output is
meant to be edited, so nothing is recorded in the manifest.
"""

from dataclasses import dataclass

from joinwright import ops
from joinwright._discovery import LOCAL_DIR, Discovery
from joinwright._engine import Result, execute_in
from joinwright._formatting import Formatter
from joinwright._generators import Context, check_name, generator
from joinwright._plan import Operation
from joinwright._workspace import Workspace
from joinwright.errors import ConflictError

__all__ = ["TESTS_DIR", "check_new_name", "new_generator", "scaffold"]

TESTS_DIR = ".joinwright/tests"
"""Where a project keeps the tests of its generators."""


@dataclass
class Options:
    """The options of :data:`new_generator`: the name of the generator to create."""

    name: str

    def __post_init__(self) -> None:
        check_name(self.name)


def module_path(name: str) -> str:
    """The file a project-local generator called ``name`` is scaffolded in."""
    return f"{LOCAL_DIR}/{name}.py"


@generator("new-generator", options=Options)
def new_generator(opts: Options, ctx: Context) -> list[Operation]:
    """Create a project-local generator, its template and its tests."""
    name = opts.name
    return [
        ops.Render("generator.py.j2", module_path(name), name=name),
        ops.Render("template.txt.j2", f"{LOCAL_DIR}/templates/{name}.txt.j2"),
        # Shared by the project's generators, so one that's there, and maybe edited, is kept.
        ops.CreateOnce(ops.Render("pytest.ini.j2", f"{TESTS_DIR}/pytest.ini")),
        ops.Render("test_generator.py.j2", f"{TESTS_DIR}/test_{name}_generator.py", name=name),
    ]


def check_new_name(name: str, discovery: Discovery) -> list[str]:
    """Check a new project-local generator can be called ``name``; return warnings.

    Raises:
        GeneratorDefinitionError: if the name isn't valid.
        ConflictError: if the project's own generators use it already.
    """
    check_name(name)
    files = discovery.local_files.get(name, ())
    if files:
        raise ConflictError(
            f"this project already has a generator named {name!r}, in {' and '.join(files)}.",
            hint="Choose another name, or edit that one.",
        )
    return discovery.warnings_for_new(name, module_path(name))


def scaffold(
    name: str, workspace: Workspace, *, dry_run: bool, formatter: Formatter | None = None
) -> Result:
    """Create the files of a generator called ``name``.

    Raises:
        ConflictError: if one of them exists with different content. Nothing is written.
        JoinwrightError: or a subclass, if they can't be written.
    """
    plan = new_generator(Options(name), Context(workspace, new_generator.name))
    try:
        return execute_in(workspace, plan, dry_run=dry_run, formatter=formatter)
    except ConflictError as exc:  # maybe another generator's file, so don't suggest deleting it
        hint = "Choose another name, or move that file and run again."
        raise ConflictError(str(exc), hint=hint) from exc
