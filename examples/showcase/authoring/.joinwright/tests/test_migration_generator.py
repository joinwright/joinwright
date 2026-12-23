"""Tests for the migration generator.

Run them with: pytest .joinwright/tests
"""

from pathlib import Path

import pytest

from joinwright.testing import Project

ROOT = Path(__file__).parents[2]  # the project whose generators to test
OPTIONS = {"name": "add_invoices"}


@pytest.fixture
def project(tmp_path: Path) -> Project:
    """A project that already has two migrations."""
    files = {
        "migrations/0001_add_users.sql": "-- users\n",
        "migrations/0002_add_teams.sql": "-- teams\n",
    }
    return Project(tmp_path, files, generators_from=ROOT)


def test_takes_the_next_number(project: Project) -> None:
    result = project.run("migration", options=OPTIONS)
    assert result.changed_paths == ("migrations/0003_add_invoices.sql",)


def test_a_second_run_changes_nothing(project: Project) -> None:
    project.assert_idempotent("migration", options=OPTIONS)


def test_an_edited_migration_is_left_alone(project: Project) -> None:
    project.run("migration", options=OPTIONS)
    project.write("migrations/0003_add_invoices.sql", "-- edited\n")
    project.run("migration", options=OPTIONS)
    assert project.read("migrations/0003_add_invoices.sql") == "-- edited\n"
