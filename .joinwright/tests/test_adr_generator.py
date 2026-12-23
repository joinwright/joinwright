"""Tests for the adr generator.

Run them with: pytest .joinwright/tests
"""

from pathlib import Path

import pytest

from joinwright.errors import OptionsError
from joinwright.testing import Project

ROOT = Path(__file__).parents[2]  # the project whose generators to test
OPTIONS = {"title": "Test generator title", "phase": 8}


def test_creates_the_first_record(tmp_path: Path) -> None:
    project = Project(tmp_path, generators_from=ROOT)
    result = project.run("adr", options=OPTIONS)
    path = "docs/decisions/0001-test-generator-title.md"
    assert result.changed_paths == (path,)
    text = project.read(path)
    assert text.startswith("# 0001: Test generator title\n")
    assert "- **Phase:** 8\n" in text


def test_a_second_run_changes_nothing(tmp_path: Path) -> None:
    project = Project(tmp_path, generators_from=ROOT)
    project.assert_idempotent("adr", options=OPTIONS)


def test_uses_the_next_number(tmp_path: Path) -> None:
    project = Project(
        tmp_path,
        {
            "docs/decisions/0001-decision-one.md": "0001 Decision one\n",
            "docs/decisions/0002-decision-two.md": "0002 Decision two\n",
        },
        generators_from=ROOT,
    )
    result = project.run("adr", options=OPTIONS)
    assert result.changed_paths == ("docs/decisions/0003-test-generator-title.md",)


def test_an_edited_record_is_left_alone(tmp_path: Path) -> None:
    project = Project(tmp_path, generators_from=ROOT)
    project.run("adr", options=OPTIONS)
    path = "docs/decisions/0001-test-generator-title.md"
    project.write(path, "edited\n")
    project.run("adr", options=OPTIONS)
    assert project.read(path) == "edited\n"


def test_title_with_nonalpha_chars(tmp_path: Path) -> None:
    project = Project(tmp_path, generators_from=ROOT)
    result = project.run("adr", options={"title": "Use `ops.X`: files/dirs?", "phase": 8})
    path = "docs/decisions/0001-use-ops-x-files-dirs.md"
    assert result.changed_paths == (path,)


@pytest.mark.parametrize("title", ["Don't cache", "Don\u2019t cache"])
def test_apostrophes_dont_split_words(tmp_path: Path, title: str) -> None:
    project = Project(tmp_path, generators_from=ROOT)
    result = project.run("adr", options={"title": title, "phase": 8})
    assert result.changed_paths == ("docs/decisions/0001-dont-cache.md",)


def test_empty_title(tmp_path: Path) -> None:
    project = Project(tmp_path, generators_from=ROOT)
    with pytest.raises(OptionsError):
        project.run("adr", options={"title": "", "phase": 8})
