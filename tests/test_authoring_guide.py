"""Tests for what docs/authoring.md says that scripts/update_showcase.py can't check.

The script fills in the guide's example files and runs its sessions.
"""

import re
import shutil
from pathlib import Path

from joinwright import Operation, Plan, anchors, generator, ops
from joinwright.cli import main
from joinwright.testing import Project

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


def test_the_anchor_examples_run(tmp_path: Path) -> None:
    [code] = re.findall(r"^```python\n(\[\n.*?^\]\n)```$", GUIDE, re.DOTALL | re.MULTILINE)
    names = {name: getattr(anchors, name) for name in anchors.__all__}
    operations = eval(code, {"ops": ops, **names})
    project = Project(
        tmp_path,
        {
            "app/main.py": '"""The app."""\n\nfrom fastapi import FastAPI\n\napp = FastAPI()\n',
            "app/models.py": "class User:\n    id: int\n",
            "app/factory.py": "def create_app():\n    app = FastAPI()\n    return app\n",
            "app/settings.py": 'class Settings:\n    plugins = ["auth"]\n',
        },
    )
    project.run(generator("examples")(lambda opts, ctx: Plan(operations)))
    assert project.read("app/main.py") == (
        '"""The app."""\n\nfrom fastapi import FastAPI\n\nconfigure_logging()\napp = FastAPI()\n'
        "app.include_router(users.router)\n"
    )
    assert "    app.include_router(users.router)\n    return app\n" in project.read(
        "app/factory.py"
    )
    assert 'plugins = ["auth", "users"]' in project.read("app/settings.py")
