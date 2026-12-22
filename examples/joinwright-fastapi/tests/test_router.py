"""The fastapi-router generator, end to end: run it on the sample app, then test the app."""

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import joinwright
from joinwright.discovery import discover
from joinwright.errors import HandEditError, OptionsError

SAMPLE_APP = Path(__file__).parent.parent / "sample-app"


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fresh copy of the sample app, with the environment's ruff on PATH to format it."""
    bin_dir = str(Path(sys.executable).parent)
    monkeypatch.setenv("PATH", os.pathsep.join([bin_dir, os.environ.get("PATH", "")]))
    ignore = shutil.ignore_patterns("__pycache__", ".*_cache", ".joinwright")
    return Path(shutil.copytree(SAMPLE_APP, tmp_path / "sample-app", ignore=ignore))


def _generate(app: Path, name: str = "invoices", *, dry_run: bool = False) -> joinwright.Result:
    return joinwright.run("fastapi-router", project=app, options={"name": name}, dry_run=dry_run)


def _check(app: Path, *args: str) -> str:
    """Run ``python -m <args>`` in the app, as its developers would; it must succeed."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST", "COV"))}
    done = subprocess.run(
        [sys.executable, "-m", *args],
        cwd=app,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stdout
    return done.stdout


def _files(app: Path) -> dict[str, str]:
    """The app's files, without what running its tools leaves behind."""
    paths = (p for p in app.rglob("*") if p.is_file())
    relative = {p.relative_to(app): p for p in paths}
    return {
        r.as_posix(): p.read_text(encoding="utf-8")
        for r, p in relative.items()
        if not any(part == "__pycache__" or part.endswith("_cache") for part in r.parts)
    }


def _dependencies(app: Path) -> list[str]:
    config = tomllib.loads((app / "pyproject.toml").read_text(encoding="utf-8"))
    return list(config["project"]["dependencies"])


def test_found_through_the_entry_point(tmp_path: Path) -> None:
    source = discover(tmp_path).get("fastapi-router").source
    assert source.kind == "package"
    assert source.detail.startswith("joinwright-fastapi ")


def test_the_sample_app_works_before_generating(app: Path) -> None:
    assert "1 passed" in _check(app, "pytest")


@pytest.mark.parametrize("name", ["invoices", "accounts"])  # sorted after and before health
def test_generated_router_passes_the_apps_tests_and_ruff(app: Path, name: str) -> None:
    result = _generate(app, name)
    assert set(result.changed_paths) == {
        "app/main.py",
        f"app/routers/{name}.py",
        f"tests/test_{name}.py",
    }
    # The generated test runs along with the one that was there.
    _check(app, "pytest", f"tests/test_{name}.py")
    _check(app, "pytest")
    _check(app, "ruff", "check", ".")
    _check(app, "ruff", "format", "--check", ".")


def test_the_router_is_registered(app: Path) -> None:
    _generate(app)
    _check(app, "pytest")
    main = (app / "app/main.py").read_text(encoding="utf-8")
    assert "from app.routers import health, invoices\n" in main
    assert main.endswith("app.include_router(health.router)\napp.include_router(invoices.router)\n")


def test_a_second_run_changes_nothing(app: Path) -> None:
    _generate(app)
    before = _files(app)
    again = _generate(app)
    assert not again.has_changes
    assert again.warnings == ()
    assert _files(app) == before


def test_a_dry_run_writes_nothing(app: Path) -> None:
    before = _files(app)
    assert _generate(app, dry_run=True).has_changes
    assert _files(app) == before


def test_several_routers(app: Path) -> None:
    _generate(app, "invoices")
    _generate(app, "users")
    _generate(app, "accounts")
    _check(app, "pytest")
    _check(app, "ruff", "check", ".")
    _check(app, "ruff", "format", "--check", ".")
    assert not _generate(app, "invoices").has_changes


@pytest.mark.parametrize("requirement", ["fastapi", "fastapi[standard]>=0.115", "FastAPI~=0.115"])
def test_an_existing_fastapi_dependency_is_left_alone(app: Path, requirement: str) -> None:
    pyproject = app / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8").replace("fastapi>=0.115", requirement)
    pyproject.write_text(text, encoding="utf-8")
    _generate(app)
    assert pyproject.read_text(encoding="utf-8") == text


def test_fastapi_is_added_to_the_dependencies_if_missing(app: Path) -> None:
    pyproject = app / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    # A similar name isn't fastapi.
    text = text.replace("fastapi>=0.115", "fastapi-pagination>=0.12")
    pyproject.write_text(text, encoding="utf-8")

    _generate(app)
    added = [d for d in _dependencies(app) if d != "fastapi-pagination>=0.12"]
    assert len(added) == 1
    assert added[0].startswith("fastapi")

    again = _generate(app)
    assert not again.has_changes
    assert again.warnings == ()


def test_a_project_without_a_project_table(app: Path) -> None:
    pyproject = app / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    start, end = text.index("[project]"), text.index("[dependency-groups]")
    poetry = '[tool.poetry]\nname = "acme-api"\n\n[tool.poetry.dependencies]\nfastapi = "*"\n\n'
    text = text[:start] + poetry + text[end:]
    pyproject.write_text(text, encoding="utf-8")
    for _ in range(2):
        warnings = _generate(app).warnings
        assert len(warnings) == 1
        assert warnings[0].startswith("didn't add fastapi to project.dependencies")
    assert pyproject.read_text(encoding="utf-8") == text
    _check(app, "pytest", "tests/test_invoices.py")
    _check(app, "ruff", "check", ".")


def test_a_hand_edited_router_is_not_overwritten(app: Path) -> None:
    _generate(app)
    router = app / "app/routers/invoices.py"
    edited = router.read_text(encoding="utf-8") + "\n# Ours now.\n"
    router.write_text(edited, encoding="utf-8")
    with pytest.raises(HandEditError):
        _generate(app)
    assert router.read_text(encoding="utf-8") == edited


@pytest.mark.parametrize("name", ["my-invoices", "class", "Invoices", "a/b", "", "app"])
def test_names_that_cant_be_a_router(app: Path, name: str) -> None:
    before = _files(app)
    with pytest.raises(OptionsError, match="can't be a router's name"):
        _generate(app, name)
    assert _files(app) == before
