"""ADR-0038: operations from installed packages are updated in place, as a ``SetKey`` is."""

import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from joinwright._cli import main
from joinwright.backends._base import ENTRY_POINT_GROUP

from .conftest import InstallPackage, write_local
from .test_repeat import Cli, cli

__all__ = ["cli"]  # the fixture

PACKAGE = '''
import re
from dataclasses import dataclass

from joinwright import Operation
from joinwright.errors import ConflictError


@dataclass(frozen=True)
class Env(Operation):
    path: str
    name: str
    value: str


def line(op):
    return f"ENV {{op.name}}={{op.value}}"


class Backend:
    name = "docker"
    extensions = ("*",)

    def supports(self, op):
        return isinstance(op, Env)

    def validate(self, source, path):
        pass

    def apply(self, source, op):
        """Raises if there's any other value, or adds a line."""
        lines = source.splitlines()
        others = [x for x in lines if x.startswith(f"ENV {{op.name}}=") and x != line(op)]
        if others and not {adds}:
            raise ConflictError(f"Env {{op.path!r}}: {{op.name}} has another value")
        return source if line(op) in lines else source + line(op) + "\\n"
'''
METHODS = {
    "identity": """
    def identity(self, op):
        return f"variable {op.name!r}"
""",
    "same_thing": """
    def same_thing(self, old, new):
        return old.name == new.name
""",
    "remove": """
    def remove(self, source, op):
        return source.replace(line(op) + "\\n", "", 1)
""",
    "replace": """
    def replace(self, source, old, new):
        lines = source.splitlines()
        found = [i for i, x in enumerate(lines) if x == line(old)]
        found += [i for i, x in enumerate(lines) if x.startswith(f"ENV {old.name}=")]
        if not found:
            raise ConflictError("it isn't there")
        lines[found[0]] = line(new)
        return "\\n".join(lines) + "\\n"
""",
    "refuses": """
    def replace(self, source, old, new):
        raise ConflictError("it shares its line with other code")
""",
    "does nothing": """
    def replace(self, source, old, new):
        return source
""",
    "only the old one": """
    def replace(self, source, old, new):
        return source.replace(line(old), line(new))
""",
    "loses its place": """
    def replace(self, source, old, new):
        from joinwright.errors import AnchorNotFoundError

        if line(old) not in source:
            raise AnchorNotFoundError("there's no such stage")
        return source.replace(line(old), line(new))
""",
    "crashes": """
    def replace(self, source, old, new):
        lines = source.split("\\n")
        lines[lines.index(line(old))] = line(new)
        return "\\n".join(lines)
""",
    "update": """
    def update(self, *args):
        raise AssertionError("it isn't joinwright's")
""",
}
ALL = ("identity", "same_thing", "remove", "replace")

GENERATOR = """
from dataclasses import dataclass

from joinwright import Context, Plan, generator, ops
{imports}

@dataclass
class Options:
    port: str = "{port}"
    name: str = "x"


@generator("{name}", options=Options, identity={identity})
def make(opts: Options, ctx: Context) -> Plan:
    return Plan([{plan}])
"""


class Story:
    """A project whose generators set one value, with ``SetKey`` or a package's operation."""

    def __init__(self, cli: Cli, package: bool) -> None:
        self.cli, self.package = cli, package
        self.path = "Dockerfile" if package else "a.toml"
        self.output = ""
        self.write()

    def write(self, *values: int) -> None:
        text = "ENV PORT={}\n" if self.package else 'PORT = "{}"\n'
        self.cli.write(self.path, "".join(text.format(value) for value in values))

    def makes(self, port: int | None, name: str = "p", identity: str = "()") -> None:
        """Change what the generator makes; ``None`` for nothing."""
        op = 'Env("Dockerfile", "PORT", opts.port)'
        if not self.package:
            op = 'ops.SetKey("a.toml", "PORT", opts.port)'
        source = GENERATOR.format(
            imports="from docker_pkg import Env\n" if self.package else "",
            port=port,
            name=name,
            identity=identity,
            plan=op if port is not None else "",
        )
        write_local(self.cli.root, f"{name}.py", source)

    @property
    def values(self) -> list[int]:
        return [int(value) for value in re.findall(r'PORT ?= ?"?(\d+)', self.cli.read(self.path))]

    def __call__(self, command: str) -> tuple[int, list[int]]:
        """Run it; returns the exit code and the values that are then in the file."""
        self.cli._capsys.readouterr()
        code = main(command.split())
        self.output = "".join(self.cli._capsys.readouterr())
        return code, self.values

    def recorded(self) -> list[tuple[str, str, bool]]:
        """Each entry's generator and value, and whether it's no longer generated."""
        edits = self.cli.manifest().edits
        return sorted(
            (e.run.generator, str(e.fields.get("value")) if e.fields else "", e.stale)
            for e in edits
        )


def install(install_package: InstallPackage, *methods: str, adds: bool = False) -> None:
    install_package(
        "joinwright-docker",
        files={
            "docker_pkg.py": PACKAGE.format(adds=adds) + "".join(METHODS[name] for name in methods)
        },
        entry_points={"docker": "docker_pkg:Backend"},
        group=ENTRY_POINT_GROUP,
    )


# --- the same as a SetKey --------------------------------------------------------------------

type Step = tuple[Callable[[Story], None] | str, tuple[int, list[int]] | None]


def makes(port: int | None, name: str = "p", identity: str = "()") -> Step:
    return lambda story: story.makes(port, name, identity), None


def by_hand(*values: int) -> Step:
    return lambda story: story.write(*values), None


BY_NAME = '("name",)'
STORIES: dict[str, list[Step]] = {
    "updated": [
        makes(1),
        ("run p", (0, [1])),
        makes(2),
        ("run p", (0, [2])),
        ("run p", (0, [2])),
    ],
    "changed by hand": [
        makes(1),
        ("run p", (0, [1])),
        by_hand(7),
        ("run p", (3, [7])),
        makes(2),
        ("run p", (3, [7])),
        ("run p --keep", (0, [7])),
        ("run p", (3, [7])),
        ("run p --overwrite", (0, [2])),
        ("run p", (0, [2])),
    ],
    "changed by hand to the new version": [
        makes(1),
        ("run p", (0, [1])),
        by_hand(2),
        makes(2),
        ("run p", (0, [2])),
        makes(3),
        ("run p", (0, [3])),
    ],
    "removed by hand": [
        makes(1),
        ("run p", (0, [1])),
        by_hand(),
        makes(2),
        ("run p", (0, [])),
        ("run p", (0, [])),
        ("run p --restore", (0, [2])),
    ],
    "another value was there": [
        by_hand(7),
        makes(1),
        ("run p", (3, [7])),
        ("run p --overwrite", (0, [1])),
        makes(2),
        ("run p", (0, [2])),
        makes(None),
        ("run p", (0, [2])),
        ("prune", (0, [2])),  # there before joinwright
    ],
    "it was there": [
        by_hand(1),
        makes(1),
        ("run p", (0, [1])),
        makes(2),
        ("run p", (0, [2])),
        makes(None),
        ("run p", (0, [2])),
        ("prune", (0, [2])),
    ],
    "off, and then changed by hand": [
        makes(1),
        ("run p", (0, [1])),
        makes(None),
        ("run p", (0, [1])),
        by_hand(7),
        ("run p", (0, [7])),
        ("prune", (0, [7])),
    ],
    "off, and on again": [
        makes(1),
        ("run p", (0, [1])),
        makes(None),
        ("run p", (0, [1])),
        makes(2),
        ("run p", (0, [2])),
        makes(None),
        ("run p", (0, [2])),
        ("prune", (0, [])),
    ],
    "another option": [
        makes(1),
        ("run p", (0, [1])),
        ("run p --port 2", (0, [2])),
        ("run p --port 3", (0, [3])),
        ("regenerate p --port 4", (0, [4])),
    ],
    "a generator without identity": [
        makes(1, identity="None"),
        ("run p", (0, [1])),
        ("run p --port 2", (3, [1])),
        ("run p --port 2 --overwrite", (0, [2])),
    ],
    "two setups": [
        makes(1, identity=BY_NAME),
        ("run p --name a", (0, [1])),
        ("run p --name b", (0, [1])),
        ("run p --name b --port 2", (0, [2])),
        ("run p --name a", (0, [1])),
        makes(3, identity=BY_NAME),
        ("regenerate", (0, [3])),
        ("regenerate --check", (0, [3])),
    ],
    "two generators, the same value": [
        makes(1),
        makes(1, "q"),
        ("run p", (0, [1])),
        ("run q", (0, [1])),
        makes(2, "q"),
        ("run q", (3, [1])),
        ("run q --overwrite", (0, [2])),
        ("run p", (3, [2])),
        ("run p --overwrite", (0, [1])),
    ],
    "two generators, two values": [
        makes(1),
        makes(2, "q"),
        ("run p", (0, [1])),
        ("run q", (3, [1])),
        ("run q --overwrite", (0, [2])),
        ("regenerate", (0, [2])),
        makes(3, "q"),
        ("regenerate", (0, [3])),
        makes(None, "q"),
        ("run q", (0, [3])),
        ("prune", (0, [])),
    ],
    "both change": [
        makes(1),
        makes(1, "q"),
        ("run p", (0, [1])),
        ("run q", (0, [1])),
        makes(2),
        makes(2, "q"),
        ("regenerate --check", (1, [1])),
        ("regenerate", (0, [2])),
        ("regenerate --check", (0, [2])),
    ],
}
HAND = ("changed by hand", "another value was there")


def tell(story: Story, steps: list[Step]) -> None:
    for number, (step, expected) in enumerate(steps):
        if isinstance(step, str):
            assert story(step) == expected, f"step {number}, {step}: {story.output}"
        else:
            step(story)


@pytest.mark.parametrize(
    ("kind", "name"),
    [
        (kind, name)
        for kind in ("SetKey", "raises", "adds")
        for name in STORIES
        if kind != "adds" or name not in HAND  # it can't tell: see the next test
    ],
)
def test_the_same_as_a_set_key(
    cli: Cli, install_package: InstallPackage, kind: str, name: str
) -> None:
    install(install_package, *ALL, "update", adds=kind == "adds")
    tell(Story(cli, kind != "SetKey"), STORIES[name])


def test_a_backend_that_adds_a_line(cli: Cli, install_package: InstallPackage) -> None:
    install(install_package, *ALL, adds=True)
    story = Story(cli, package=True)
    changed = [makes(1), ("run p", (0, [1])), by_hand(7), makes(2), ("run p", (0, [7]))]
    tell(story, [*changed])
    assert "removed by hand" in story.output
    tell(story, [("run p --overwrite", (0, [7])), ("run p --restore", (0, [7, 2]))])
    (cli.root / ".joinwright/manifest.toml").unlink()
    tell(story, [by_hand(7), ("run p", (0, [7, 2])), makes(3), ("run p", (0, [7, 3]))])
    tell(story, [makes(None), ("run p", (0, [7, 3])), ("prune", (0, [7]))])


def test_the_messages(cli: Cli, install_package: InstallPackage) -> None:
    install(install_package, *ALL)
    story = Story(cli, package=True)
    tell(story, [by_hand(7), makes(1), ("run p", (3, [7]))])
    assert "PORT has another value" in story.output
    assert "or run with --overwrite to replace it" in story.output
    tell(story, [("run p --overwrite", (0, [1])), by_hand(7), ("run p", (3, [7]))])
    assert "Dockerfile: variable 'PORT'\nNothing was written." in story.output
    tell(story, [by_hand(1), makes(2, "q"), ("run q", (3, [1]))])
    assert "another generator, p, set it." in story.output
    tell(story, [("run q --overwrite", (0, [2]))])
    assert "updated variable 'PORT' in Dockerfile, last set by p." in story.output


@pytest.mark.parametrize("adds", [False, True])
def test_a_value_by_hand_that_another_run_makes(
    cli: Cli, install_package: InstallPackage, adds: bool
) -> None:
    """It may be the user's own line, so ``prune`` leaves it, unlike a ``SetKey``'s."""
    install(install_package, *ALL, adds=adds)
    story = Story(cli, package=True)
    tell(story, [makes(1), ("run p", (0, [1])), by_hand(2), makes(2, "q"), ("run q", (0, [2]))])
    tell(story, [makes(None, "q"), ("run q", (0, [2])), ("prune", (0, [2]))])


def test_a_value_that_was_changed_back(cli: Cli, install_package: InstallPackage) -> None:
    """The first run's record is still there, unlike a ``SetKey``'s."""
    install(install_package, *ALL)
    story = Story(cli, package=True)
    tell(story, [makes(3), ("run p", (0, [3])), by_hand(1), makes(1, "q"), ("run q", (0, [1]))])
    tell(story, [by_hand(3), makes(None), ("run p", (0, [3]))])
    assert "no longer generates this" in story.output
    tell(story, [("prune", (0, []))])


# --- backends without the methods it needs ---------------------------------------------------

STORY = [makes(1), ("run p", (0, [1])), makes(2)]


@pytest.mark.parametrize(
    "methods", [(), ("identity",), ("identity", "same_thing", "remove"), ("replace",)]
)
def test_other_backends_behave_as_before(
    cli: Cli, install_package: InstallPackage, methods: tuple[str, ...]
) -> None:
    install(install_package, *methods)
    tell(Story(cli, True), [*STORY, ("run p", (3, [1])), ("run p --overwrite", (3, [1]))])


@pytest.mark.parametrize("methods", [(), ("identity",), ("replace",)])
def test_other_backends_that_add_a_line(
    cli: Cli, install_package: InstallPackage, methods: tuple[str, ...]
) -> None:
    install(install_package, *methods, adds=True)
    tell(Story(cli, True), [*STORY, ("run p", (0, [1, 2])), ("run p", (0, [1, 2]))])


@pytest.mark.parametrize("adds", [False, True])
def test_without_an_identity_its_like_a_statement(
    cli: Cli, install_package: InstallPackage, adds: bool
) -> None:
    install(install_package, "same_thing", "replace", "remove", adds=adds)
    story = Story(cli, package=True)
    tell(story, [*STORY, ("run p", (0, [2])), ("run p", (0, [2]))])
    tell(story, [makes(2, "q"), ("run q", (0, [2])), makes(3)])
    # Another generator has the old one too, so it isn't replaced.
    tell(story, [("run p", (0, [2, 3]) if adds else (3, [2]))])


# --- a plan that sets it twice ---------------------------------------------------------------


@pytest.mark.parametrize("adds", [False, True])
def test_two_values_in_a_plan(cli: Cli, install_package: InstallPackage, adds: bool) -> None:
    install(install_package, *ALL, adds=adds)
    story = Story(cli, package=True)
    story.makes(1)
    path = cli.root / ".joinwright/generators/p.py"
    env = 'Env("Dockerfile", "PORT", opts.port)'
    path.write_text(path.read_text().replace(env, f'{env}, Env("Dockerfile", "PORT", "2")'))
    code, values = story("run p")
    assert (code, values) == (1, [])
    assert "the plan has Env for variable 'PORT' twice, so the first has no effect" in story.output
    path.write_text(path.read_text().replace('"2")', "opts.port)"))
    assert story("run p") == (0, [1])  # the same one twice does no harm


def test_two_anchors_and_one_identity(cli: Cli, install_package: InstallPackage) -> None:
    """The identity decides, whatever the fields are called."""
    package = PACKAGE.format(adds=True).replace(
        "    value: str\n", "    value: str\n    anchor: str = ''\n"
    )
    install_package(
        "joinwright-docker",
        files={"docker_pkg.py": package + "".join(METHODS[name] for name in ALL)},
        entry_points={"docker": "docker_pkg:Backend"},
        group=ENTRY_POINT_GROUP,
    )
    story = Story(cli, package=True)
    story.makes(1)
    path = cli.root / ".joinwright/generators/p.py"
    env = 'Env("Dockerfile", "PORT", opts.port)'
    two = f'{env}, Env("Dockerfile", "PORT", "2", anchor="x")'
    path.write_text(path.read_text().replace(env, two))
    assert story("run p") == (1, [])
    assert "the plan has Env for variable 'PORT' twice" in story.output


def test_two_values_in_a_plan_without_an_identity(
    cli: Cli, install_package: InstallPackage
) -> None:
    install(install_package, *ALL, adds=True)
    story = Story(cli, package=True)
    story.makes(1)
    path = cli.root / ".joinwright/generators/p.py"
    source = path.read_text().replace(
        "import Env\n", "import Env, Backend\n\nBackend.identity = lambda self, op: None\n"
    )
    env = 'Env("Dockerfile", "PORT", opts.port)'
    path.write_text(source.replace(env, f'{env}, Env("Dockerfile", "PORT", "2")'))
    assert story("run p") == (0, [1, 2])


# --- two runs that each have a line ----------------------------------------------------------


@pytest.fixture
def two_lines(cli: Cli, install_package: InstallPackage) -> Story:
    """Generators ``p`` and ``q`` each have a line, as runs before 0.3.0 left them."""
    install(install_package, "identity", "remove", adds=True)
    story = Story(cli, package=True)
    tell(story, [makes(1), makes(2, "q"), ("run p", (0, [1])), ("run q", (0, [1, 2]))])
    sys.modules["docker_pkg"].Backend.replace = _replace
    return story


def _replace(self: object, source: str, old: object, new: object) -> str:
    line = sys.modules["docker_pkg"].line
    assert line(old) in source
    return source.replace(line(old), line(new), 1)


def test_each_run_updates_its_own_line(two_lines: Story) -> None:
    story = two_lines
    tell(story, [makes(3), ("run p", (0, [3, 2]))])
    assert "Warning" not in story.output
    assert story.recorded() == [("p", "3", False), ("q", "2", False)]
    tell(story, [makes(4, "q"), ("regenerate", (0, [3, 4])), ("regenerate --check", (0, [3, 4]))])
    tell(story, [makes(None, "q"), ("run q", (0, [3, 4])), ("prune", (0, [3]))])


def test_one_line_becomes_what_the_other_is(two_lines: Story) -> None:
    story = two_lines
    tell(story, [makes(2), ("run p", (0, [1, 2]))])  # the file isn't repaired
    assert "no longer generates this" in story.output
    assert story.recorded() == [("p", "1", True), ("p", "2", False), ("q", "2", False)]
    tell(story, [("prune", (0, [2])), makes(None), ("run p", (0, [2])), ("prune", (0, [2]))])


def test_a_line_that_was_removed_isnt_the_other_runs(two_lines: Story) -> None:
    story = two_lines
    tell(story, [by_hand(2), makes(3), ("run p", (0, [2]))])
    assert "removed by hand" in story.output


def test_a_third_run_and_two_lines(two_lines: Story) -> None:
    story = two_lines
    tell(story, [makes(5, "r"), ("run r", (3, [1, 2]))])
    assert "Dockerfile: variable 'PORT' has another value" in story.output
    tell(story, [("run r --overwrite", (0, [5, 2]))])
    assert story.recorded() == [("q", "2", False), ("r", "5", False)]


def test_a_line_that_was_there_before(two_lines: Story) -> None:
    """Whose line was there before doesn't matter for the others."""
    story = two_lines
    (story.cli.root / ".joinwright/manifest.toml").unlink()
    tell(story, [by_hand(2), makes(2, "q"), ("run q", (0, [2]))])  # q's was
    del sys.modules["docker_pkg"].Backend.replace
    tell(story, [("run p", (0, [2, 1]))])
    sys.modules["docker_pkg"].Backend.replace = _replace
    tell(story, [makes(3), ("run p", (0, [2, 3])), makes(None), ("run p", (0, [2, 3]))])
    tell(story, [("prune", (0, [2]))])


# --- replace() that can't, or doesn't --------------------------------------------------------


@pytest.mark.parametrize("method", ["identity", "same_thing"])
def test_replace_refuses(cli: Cli, install_package: InstallPackage, method: str) -> None:
    install(install_package, method, "refuses")
    story = Story(cli, package=True)
    tell(story, [*STORY, ("run p", (3, [1]))])
    if method == "identity":
        assert "It shares its line with other code" in story.output
        tell(story, [("run p --overwrite", (3, [1])), by_hand(7), ("run p", (3, [7]))])
        assert "it shares its line with other code" in story.output
        assert "--overwrite can't replace the ones with a reason" in story.output
        (cli.root / ".joinwright/manifest.toml").unlink()
        tell(story, [("run p", (3, [7]))])
    assert "--overwrite" not in story.output


@pytest.mark.parametrize("method", ["identity", "same_thing"])
def test_replace_does_nothing(cli: Cli, install_package: InstallPackage, method: str) -> None:
    install(install_package, method, "does nothing", adds=True)
    story = Story(cli, package=True)
    tell(story, [*STORY, ("run p", (1, [1]))])
    assert "The docker edit backend didn't replace" in story.output
    assert story.recorded() == [("p", "1", False)]


@pytest.mark.parametrize(
    ("method", "reason"),
    [
        ("only the old one", "its replace() returned the file as it was"),
        ("crashes", "ValueError"),
        ("loses its place", "there's no such stage"),
    ],
)
def test_replace_only_knows_the_recorded_one(
    cli: Cli, install_package: InstallPackage, method: str, reason: str
) -> None:
    """That's enough until something was changed by hand. Then the backend is at fault."""
    install(install_package, "identity", method)
    story = Story(cli, package=True)
    failed = "he docker edit backend didn't replace variable 'PORT' in Dockerfile: "
    tell(story, [*STORY, ("run p", (0, [2])), by_hand(7), makes(3), ("run p", (3, [7]))])
    assert "1 edit was changed by hand" in story.output
    assert failed in story.output
    tell(story, [("run p --keep", (0, [7])), ("run p --overwrite", (1, [7]))])
    assert failed in story.output
    assert reason in story.output
    (cli.root / ".joinwright/manifest.toml").unlink()
    tell(story, [("run p", (3, [7]))])  # nobody recorded it
    assert "PORT has another value" in story.output
    assert "run with --overwrite" not in story.output


def test_the_first_of_several_is_the_new_version(cli: Cli, install_package: InstallPackage) -> None:
    """Then ``replace()`` rightly changes nothing, so the hint says what to do."""
    install(install_package, *ALL)
    story = Story(cli, package=True)
    tell(story, [by_hand(2, 7), makes(2), ("run p --overwrite", (1, [2, 7]))])
    assert "If it's there more than once: keep one variable 'PORT'" in story.output


@pytest.mark.parametrize("before", [[makes(1), ("run p", (0, [1]))], []])
def test_its_there_more_than_once(
    cli: Cli, install_package: InstallPackage, before: list[Step]
) -> None:
    """A value next to the recorded one, or two that nobody recorded."""
    install(install_package, *ALL)
    story = Story(cli, package=True)
    tell(story, [*before, by_hand(1, 7), makes(2), ("run p", (3, [1, 7]))])
    assert "Dockerfile may have variable 'PORT' more than once" in story.output
    assert "run with --overwrite" not in story.output
    tell(story, [("run p --overwrite", (3, [1, 7]))])
    assert "Keep one variable 'PORT' in Dockerfile and run again." in story.output
    tell(story, [by_hand(1), ("run p --overwrite", (0, [2]))])


# --- manifests, and processes of their own ---------------------------------------------------


OLD = """\
# What joinwright generated in this project, so it can update its own output and
# protect your edits. Written by joinwright; commit it with your code.
version = 1

[[edits]]
path = "Dockerfile"
op = "docker_pkg:Env"
fields = { name = "PORT", value = "1" }
run = { generator = "p" }
stale = true

[[edits]]
path = "Dockerfile"
op = "docker_pkg:Env"
fields = { name = "PORT", value = "2" }
run = { generator = "p" }
"""


@pytest.mark.parametrize(("adds", "there"), [(True, [1, 2]), (False, [2])])
def test_a_manifest_of_0_1_0_or_0_2_0(
    cli: Cli, install_package: InstallPackage, adds: bool, there: list[int]
) -> None:
    """Both write this: if the backend adds a line, or if the 1 was changed to 2 by hand."""
    install(install_package, *ALL, adds=adds)
    story = Story(cli, package=True)
    tell(story, [by_hand(*there), makes(3)])
    (cli.root / ".joinwright/manifest.toml").write_text(OLD)
    first = there[:-1]
    tell(story, [("run p", (0, [*first, 3])), ("run p", (0, [*first, 3]))])
    assert story.recorded() == [*([("p", "1", True)] if adds else []), ("p", "3", False)]
    tell(story, [("prune", (0, [3])), ("run p", (0, [3]))])


@pytest.mark.parametrize("command", ["prune", "forget --prune p", "run other"])
def test_in_a_process_of_its_own(cli: Cli, install_package: InstallPackage, command: str) -> None:
    """There, only joinwright imports the package, and nothing has loaded its backend yet."""
    install(install_package, *ALL)
    story = Story(cli, package=True)
    tell(story, [makes(1), ("run p", (0, [1])), makes(None), ("run p", (0, [1]))])
    write_local(cli.root, "p.py", "")
    write_local(
        cli.root,
        "other.py",
        "from joinwright import Plan, generator\n\n\n"
        '@generator("other")\ndef other(opts, ctx):\n    return Plan([])\n',
    )
    site = Path(sys.modules["docker_pkg"].__file__ or "").parent
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from joinwright._cli import main; sys.exit(main())",
            *command.split(),
        ],
        cwd=cli.root,
        env={**os.environ, "PYTHONPATH": str(site)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "isn't installed" not in done.stdout + done.stderr
    assert story.values == ([1] if command == "run other" else [])


def test_a_package_that_is_gone(cli: Cli, install_package: InstallPackage) -> None:
    install(install_package, *ALL)
    story = Story(cli, package=True)
    tell(story, [makes(1), ("run p", (0, [1]))])
    sys.modules["docker_pkg"].Backend.supports = lambda self, op: False
    write_local(
        cli.root, "p.py", GENERATOR.format(imports="", port=1, name="p", identity="()", plan="")
    )
    assert story("run p") == (0, [1])
