"""Tests for what README.md says that scripts/update_showcase.py can't check."""

import re
import tomllib
from pathlib import Path

import pytest

from joinwright._cli import main

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
CI = ROOT / ".github" / "workflows" / "ci.yml"
VERSIONS = re.findall(r"Python :: (3\.\d+)", " ".join(PROJECT["classifiers"]))


def test_links_work_on_pypi() -> None:
    """PyPI shows the README too, where a relative link leads nowhere."""
    links = re.findall(r"\]\(([^)]+)\)|(?:src|srcset|href)=\"([^\"]+)\"", README)
    assert len(links) > 10
    assert [a or b for a, b in links if not (a or b).startswith("https://")] == []


def test_links_to_this_repository_lead_somewhere() -> None:
    paths = re.findall(r"github\.com/joinwright/joinwright/(?:blob|tree)/main/([^)#]+)", README)
    assert paths
    assert [path for path in paths if not (ROOT / path).exists()] == []


def test_the_python_example_shows_a_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """For someone who follows the page from the top, so after its commands."""
    monkeypatch.chdir(tmp_path)
    section = README.split("## Getting started")[1].split("\n## ")[0]
    for command in re.findall(r"^\$ joinwright (.*)$", section, re.MULTILINE):
        assert main(command.split()) == 0
    capsys.readouterr()
    [code] = re.findall(r"^```python\n(.*?)^```$", section, re.DOTALL | re.MULTILINE)
    exec(code, {})
    assert "+Hello from Grace!" in capsys.readouterr().out


def test_every_extra_is_listed() -> None:
    table = README.split("## Installation")[1].split("\n## ")[0]
    assert set(re.findall(r"`joinwright\[(\w+)\]`", table)) == set(PROJECT["optional-dependencies"])


def test_python_versions() -> None:
    assert PROJECT["requires-python"] == f">={VERSIONS[0]}"
    assert f"needs Python {VERSIONS[0]} or newer" in README


@pytest.mark.skipif(not CI.exists(), reason="the sdist has no workflows")
def test_the_classifiers_are_the_versions_ci_tests() -> None:
    [matrix] = re.findall(r"python-version: \[(.*)\]", CI.read_text(encoding="utf-8"))
    assert re.findall(r"3\.\d+", matrix) == VERSIONS
