"""Tests for the route generator.

Run them with: pytest .joinwright/tests
"""

import shutil
from pathlib import Path

import pytest

from joinwright.testing import Project

ROOT = Path(__file__).parents[2]  # the project whose generators to test
OPTIONS = {"name": "example"}


@pytest.fixture
def project(tmp_path: Path) -> Project:
    """A copy of the app, to run the generator in."""
    for directory in ("app", "tests"):
        shutil.copytree(ROOT / directory, tmp_path / directory)
    return Project(tmp_path, generators_from=ROOT)


def test_adds_a_route_that_answers(project: Project) -> None:
    result = project.run("route", options=OPTIONS)
    assert set(result.changed_paths) == {
        "app/routes/example.py",
        "app/main.py",
        "tests/test_smoke.py",
    }
    project.python("-m", "pytest")  # the app's own tests, which now call /example/ too


def test_a_second_run_changes_nothing(project: Project) -> None:
    project.assert_idempotent("route", options=OPTIONS)
