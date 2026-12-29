"""Tests for what docs/authoring.md says that scripts/update_showcase.py can't check.

The script fills in the guide's example files and runs its sessions.
"""

import re
import shutil
import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest

from joinwright import Generator, NoOptions, Operation, Plan, anchors, generator, ops
from joinwright._cli import main
from joinwright.errors import HandEditError
from joinwright.testing import Project

from .conftest import InstallPackage

ROOT = Path(__file__).parent.parent
GUIDE = (ROOT / "docs" / "authoring.md").read_text(encoding="utf-8")
APP = ROOT / "examples" / "showcase" / "editing"  # the app, with the tutorial's result


def test_the_table_has_every_op() -> None:
    table = GUIDE.split("## What do I use?")[1].split("\n## ")[0]
    names = {n for n in ops.__all__ if isinstance(o := getattr(ops, n), type) and _is_op(o)}
    assert "AddImport" in names
    assert set(re.findall(r"`ops\.(\w+)`", table)) == names


def _is_op(cls: type) -> bool:
    return issubclass(cls, Operation)


def test_the_tutorial_starts_from_what_the_scaffold_creates(tmp_path: Path) -> None:
    app = shutil.copytree(APP, tmp_path / "acme", ignore=shutil.ignore_patterns(".joinwright"))
    assert main(["new-generator", "route", "--project", str(app)]) == 0
    scaffold, finished = _joinwright_files(app), _joinwright_files(APP)
    # The guide renames the template and replaces everything but pytest.ini.
    template = scaffold.pop("generators/templates/route.txt.j2")
    assert "{{ name }}" in template
    assert scaffold.keys() | {"generators/templates/route.py.j2"} == finished.keys()
    assert scaffold["tests/pytest.ini"] == finished["tests/pytest.ini"]


def _joinwright_files(project: Path) -> dict[str, str]:
    root = project / ".joinwright"
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in root.rglob("*")
        if path.is_file() and "cache" not in str(path.relative_to(root))
    }


def _plan_in(section: str) -> Generator[NoOptions]:
    """A generator with the list of ops shown in a section of the guide."""
    text = GUIDE.split(f"\n### {section}\n")[1].split("\n### ")[0]
    [code] = re.findall(r"^```python\n(\[\n.*?^\]\n)```$", text, re.DOTALL | re.MULTILINE)
    names = {name: getattr(anchors, name) for name in anchors.__all__}
    operations = eval(code, {"ops": ops, **names})
    return generator("example")(lambda opts, ctx: Plan(operations))


def test_the_dependency_example_is_idempotent(tmp_path: Path) -> None:
    project = Project(tmp_path, {"pyproject.toml": ""})
    project.assert_idempotent(_plan_in("Order"))
    assert tomllib.loads(project.read("pyproject.toml")) == {
        "project": {"name": "acme", "version": "0.1.0", "dependencies": ["fastapi>=0.115"]}
    }


def test_the_anchor_examples_are_idempotent(tmp_path: Path) -> None:
    project = Project(
        tmp_path,
        {
            "app/main.py": '"""The app."""\n\nfrom fastapi import FastAPI\n\napp = FastAPI()\n',
            "app/models.py": "class User:\n    id: int\n",
            "app/factory.py": "def create_app():\n    app = FastAPI()\n    return app\n",
            "app/settings.py": 'class Settings:\n    plugins = ["auth"]\n',
        },
    )
    project.assert_idempotent(_plan_in("Anchors"))
    assert project.read("app/main.py") == (
        '"""The app."""\n\nfrom fastapi import FastAPI\n\nconfigure_logging()\napp = FastAPI()\n'
        "app.include_router(users.router)\n"
    )
    assert "    app.include_router(users.router)\n    return app\n" in project.read(
        "app/factory.py"
    )
    assert 'plugins = ["auth", "users"]' in project.read("app/settings.py")


@pytest.fixture
def port(install_package: InstallPackage) -> Callable[[str], Generator[NoOptions]]:
    """A generator that sets PORT, with the guide's backend."""
    section = GUIDE.split("\n### Operations of your own\n")[1]
    [code] = re.findall(r"^```python\n(.*?)^```$", section, re.DOTALL | re.MULTILINE)
    install_package(
        "joinwright-acme",
        files={"joinwright_acme/__init__.py": "", "joinwright_acme/docker.py": code},
        entry_points={"docker": "joinwright_acme.docker:DockerBackend"},
        group="joinwright.backends",
    )
    from joinwright_acme.docker import SetEnv  # type: ignore[import-not-found]

    def port(value: str) -> Generator[NoOptions]:
        operation = SetEnv("Dockerfile", "PORT", value)
        return generator("port")(lambda opts, ctx: Plan([operation]))

    return port


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("", ""),
        ("FROM python", "FROM python\n"),
        ("FROM python\n", "FROM python\n"),
        ("# x\u2028y\x0cz\nFROM python", "# x\u2028y\x0cz\nFROM python\n"),
        ("# ENV PORT=1\n", "# ENV PORT=1\n"),
    ],
)
def test_the_backend_leaves_the_rest_of_the_file(
    tmp_path: Path, port: Callable[[str], Generator[NoOptions]], before: str, after: str
) -> None:
    project = Project(tmp_path, {"Dockerfile": before})
    for value in ("1", "2", "1"):
        project.assert_idempotent(port(value))
        assert project.read("Dockerfile") == f"{after}ENV PORT={value}\n"
    project.write("Dockerfile", f"{after}ENV PORT=1")  # an editor that drops the last newline
    project.assert_idempotent(port("2"))
    assert project.read("Dockerfile") == f"{after}ENV PORT=2"
    project.assert_idempotent(port("1"))
    project.run(generator("port")(lambda opts, ctx: Plan([])))
    assert main(["prune", "--project", str(tmp_path)]) == 0
    assert project.read("Dockerfile") == after.removesuffix("\n")


def test_the_example_of_a_backend(
    tmp_path: Path, port: Callable[[str], Generator[NoOptions]]
) -> None:
    project = Project(tmp_path, {"Dockerfile": "FROM python\n"})
    project.assert_idempotent(port("8080"))
    project.write("other", "")  # the backend is asked about other files too
    project.assert_idempotent(port("9000"))
    assert project.read("Dockerfile") == "FROM python\nENV PORT=9000\n"
    project.write("Dockerfile", "FROM python\nENV PORT=1\n")
    with pytest.raises(HandEditError):
        project.run(port("7000"))
    project.run(port("7000"), on_hand_edit="overwrite")
    assert project.read("Dockerfile") == "FROM python\nENV PORT=7000\n"
    project.write("Dockerfile", "FROM python\nENV PORT=7000\nENV PORT=1\n")
    with pytest.raises(HandEditError, match="more than once"):
        project.run(port("8080"))
    project.write("Dockerfile", "FROM python\nENV PORT=7000\n")
    project.run(generator("port")(lambda opts, ctx: Plan([])))
    assert main(["prune", "--project", str(tmp_path)]) == 0
    assert project.read("Dockerfile") == "FROM python\n"
