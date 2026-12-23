"""The fastapi-router generator, end to end: run it on the sample app, then test the app."""

import shutil
import tomllib
from pathlib import Path

import pytest

from joinwright import Result
from joinwright.discovery import discover
from joinwright.errors import HandEditError, OptionsError
from joinwright.testing import Project
from joinwright_fastapi.router import router

SAMPLE_APP = Path(__file__).parent.parent / "sample-app"


@pytest.fixture
def app(tmp_path: Path) -> Project:
    """A fresh copy of the sample app."""
    ignore = shutil.ignore_patterns("__pycache__", ".*_cache", ".joinwright")
    return Project(shutil.copytree(SAMPLE_APP, tmp_path / "sample-app", ignore=ignore))


def _generate(app: Project, name: str = "invoices", *, dry_run: bool = False) -> Result:
    return app.run(router, options={"name": name}, dry_run=dry_run)


def _files(app: Project) -> dict[str, str]:
    """The app's files, without what running its tools leaves behind."""
    paths = (p for p in app.root.rglob("*") if p.is_file())
    relative = {p.relative_to(app.root): p for p in paths}
    return {
        r.as_posix(): p.read_text(encoding="utf-8")
        for r, p in relative.items()
        if not any(part == "__pycache__" or part.endswith("_cache") for part in r.parts)
    }


def _dependencies(app: Project) -> list[str]:
    config = tomllib.loads(app.read("pyproject.toml"))
    return list(config["project"]["dependencies"])


def test_found_through_the_entry_point(tmp_path: Path) -> None:
    source = discover(tmp_path).get("fastapi-router").source
    assert source.kind == "package"
    assert source.detail.startswith("joinwright-fastapi ")


def test_the_sample_app_works_before_generating(app: Project) -> None:
    assert "1 passed" in app.python("-m", "pytest")


@pytest.mark.parametrize("name", ["invoices", "accounts"])  # sorted after and before health
def test_generated_router_passes_the_apps_tests_and_ruff(app: Project, name: str) -> None:
    result = _generate(app, name)
    assert set(result.changed_paths) == {
        "app/main.py",
        f"app/routers/{name}.py",
        f"tests/test_{name}.py",
    }
    # The generated test runs along with the one that was there.
    app.python("-m", "pytest", f"tests/test_{name}.py")
    app.python("-m", "pytest")
    app.python("-m", "ruff", "check", ".")
    app.python("-m", "ruff", "format", "--check", ".")


def test_the_router_is_registered(app: Project) -> None:
    _generate(app)
    app.python("-m", "pytest")
    main = app.read("app/main.py")
    assert "from app.routers import health, invoices\n" in main
    assert main.endswith("app.include_router(health.router)\napp.include_router(invoices.router)\n")


def test_a_second_run_changes_nothing(app: Project) -> None:
    _generate(app)
    before = _files(app)
    app.assert_idempotent("fastapi-router", options={"name": "invoices"})  # by its entry point
    assert _files(app) == before


def test_a_dry_run_writes_nothing(app: Project) -> None:
    before = _files(app)
    assert _generate(app, dry_run=True).has_changes
    assert _files(app) == before


def test_several_routers(app: Project) -> None:
    _generate(app, "invoices")
    _generate(app, "users")
    _generate(app, "accounts")
    app.python("-m", "pytest")
    app.python("-m", "ruff", "check", ".")
    app.python("-m", "ruff", "format", "--check", ".")
    assert not _generate(app, "invoices").has_changes


@pytest.mark.parametrize("requirement", ["fastapi", "fastapi[standard]>=0.115", "FastAPI~=0.115"])
def test_an_existing_fastapi_dependency_is_left_alone(app: Project, requirement: str) -> None:
    text = app.read("pyproject.toml").replace("fastapi>=0.115", requirement)
    app.write("pyproject.toml", text)
    _generate(app)
    assert app.read("pyproject.toml") == text


def test_fastapi_is_added_to_the_dependencies_if_missing(app: Project) -> None:
    text = app.read("pyproject.toml")
    # A similar name isn't fastapi.
    text = text.replace("fastapi>=0.115", "fastapi-pagination>=0.12")
    app.write("pyproject.toml", text)

    _generate(app)
    added = [d for d in _dependencies(app) if d != "fastapi-pagination>=0.12"]
    assert len(added) == 1
    assert added[0].startswith("fastapi")

    again = _generate(app)
    assert not again.has_changes
    assert again.warnings == ()


def test_a_project_without_a_project_table(app: Project) -> None:
    text = app.read("pyproject.toml")
    start, end = text.index("[project]"), text.index("[dependency-groups]")
    poetry = '[tool.poetry]\nname = "acme-api"\n\n[tool.poetry.dependencies]\nfastapi = "*"\n\n'
    text = text[:start] + poetry + text[end:]
    app.write("pyproject.toml", text)
    for _ in range(2):
        warnings = _generate(app).warnings
        assert len(warnings) == 1
        assert warnings[0].startswith("didn't add fastapi to project.dependencies")
    assert app.read("pyproject.toml") == text
    app.python("-m", "pytest", "tests/test_invoices.py")
    app.python("-m", "ruff", "check", ".")


def test_a_hand_edited_router_is_not_overwritten(app: Project) -> None:
    _generate(app)
    path = "app/routers/invoices.py"
    edited = app.read(path) + "\n# Ours now.\n"
    app.write(path, edited)
    with pytest.raises(HandEditError):
        _generate(app)
    assert app.read(path) == edited


@pytest.mark.parametrize("name", ["my-invoices", "class", "Invoices", "a/b", "", "app"])
def test_names_that_cant_be_a_router(app: Project, name: str) -> None:
    before = _files(app)
    with pytest.raises(OptionsError, match="can't be a router's name"):
        _generate(app, name)
    assert _files(app) == before
