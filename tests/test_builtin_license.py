"""Tests for the built-in ``license`` generator."""

import hashlib
from pathlib import Path

import pytest

import joinwright
from joinwright import _builtins
from joinwright._builtins.license import Kind, LicenseOptions, license_file
from joinwright._discovery import discover
from joinwright._generators import Context, default_templates_dir
from joinwright._options import option_specs
from joinwright._workspace import Workspace
from joinwright.errors import ConflictError, OptionsError
from joinwright.testing import Project, assert_snapshot
from tests.conftest import SNAPSHOTS

TEMPLATES = Path(_builtins.__file__).parent / "templates"
# SHA-256 of https://www.apache.org/licenses/LICENSE-2.0.txt, which the template must match
# byte for byte. If this fails, the template was edited.
APACHE_SHA256 = "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"

MIT = {"holder": "Ada Lovelace", "year": 2026}


def test_is_a_builtin(tmp_path: Path) -> None:
    assert license_file in _builtins.GENERATORS
    found = discover(tmp_path).get("license")
    assert found.generator is license_file
    assert found.source.label == "built-in"
    assert license_file.description == "Add a LICENSE file."
    assert default_templates_dir(license_file) == TEMPLATES


def test_options() -> None:
    specs = {spec.name: spec for spec in option_specs(LicenseOptions)}
    assert [spec.flag for spec in specs.values()] == ["--kind", "--holder", "--year"]
    assert specs["kind"].type is Kind
    assert specs["kind"].default is Kind.MIT
    assert [kind.value for kind in Kind] == ["mit", "apache-2.0"]
    assert specs["holder"].optional and not specs["holder"].required
    assert specs["year"].optional and not specs["year"].required
    assert "mit only" in specs["holder"].help


def test_mit(tmp_path: Path) -> None:
    project = Project(tmp_path)
    result = project.run("license", options=MIT)
    assert result.changed_paths == ("LICENSE",)
    assert_snapshot(project.read("LICENSE"), SNAPSHOTS / "license_mit.txt")


def test_apache_is_the_verbatim_license_text(tmp_path: Path) -> None:
    template = (TEMPLATES / "apache-2.0.txt.j2").read_bytes()
    assert hashlib.sha256(template).hexdigest() == APACHE_SHA256
    Project(tmp_path).run("license", options={"kind": Kind.APACHE})
    assert (tmp_path / "LICENSE").read_bytes() == template


def test_calling_the_generator_directly(tmp_path: Path) -> None:
    plan = license_file(LicenseOptions(**MIT), Context(Workspace(tmp_path), "license"))  # type: ignore[arg-type]
    (op,) = plan.ops
    assert isinstance(op, joinwright.ops.Render)
    assert (op.template, op.path, dict(op.context)) == ("mit.txt.j2", "LICENSE", MIT)
    assert plan.templates is not None
    assert plan.templates.names() == ["apache-2.0.txt.j2", "mit.txt.j2"]


@pytest.mark.parametrize("kind", [Kind.MIT, Kind.APACHE])
def test_rerun_changes_nothing(tmp_path: Path, kind: Kind) -> None:
    options = {"kind": kind, **(MIT if kind is Kind.MIT else {})}
    Project(tmp_path).assert_idempotent("license", options=options)


def test_existing_different_license_is_a_conflict(tmp_path: Path) -> None:
    project = Project(tmp_path, {"LICENSE": "All rights reserved.\n"})
    with pytest.raises(ConflictError, match=r"^Render 'LICENSE': the file already exists"):
        project.run("license", options=MIT)
    assert project.read("LICENSE") == "All rights reserved.\n"


def test_switching_license_kind_updates_the_license(tmp_path: Path) -> None:
    project = Project(tmp_path)
    project.run("license", options=MIT)
    result = project.run("license", options={"kind": Kind.APACHE})
    assert result.changed_paths == ("LICENSE",)
    assert result.warnings == (
        "updated LICENSE, last written by license --holder 'Ada Lovelace' --year 2026.",
    )


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({}, "--holder and --year are required for --kind mit"),
        ({"holder": "Ada"}, "--holder and --year are required for --kind mit"),
        ({"year": 2026}, "--holder and --year are required for --kind mit"),
        ({"holder": " ", "year": 2026}, "--holder must not be blank"),
        ({"holder": "", "year": 2026}, "--holder must not be blank"),
        (
            {"kind": Kind.APACHE, "holder": "Ada"},
            "--holder and --year don't apply to --kind apache",
        ),
        ({"kind": Kind.APACHE, "year": 2026}, "--holder and --year don't apply to --kind apache"),
    ],
)
def test_holder_and_year_are_checked_per_kind(
    tmp_path: Path, options: dict[str, object], message: str
) -> None:
    with pytest.raises(OptionsError, match=rf"^invalid options for generator 'license': {message}"):
        Project(tmp_path).run("license", options=options)


def test_mit_matches_the_spdx_text(tmp_path: Path) -> None:
    project = Project(tmp_path)
    project.run("license", options=MIT)
    text = project.read("LICENSE")
    assert text.startswith("MIT License\n\nCopyright (c) 2026 Ada Lovelace\n\nPermission ")
