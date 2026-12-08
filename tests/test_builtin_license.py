"""Tests for the built-in ``license`` generator."""

import hashlib
from pathlib import Path

import pytest

import joinwright
from joinwright import builtins
from joinwright.builtins.license import Kind, LicenseOptions, license_file
from joinwright.discovery import discover
from joinwright.errors import ConflictError, OptionsError
from joinwright.generators import Context
from joinwright.options import option_specs
from joinwright.workspace import Workspace
from tests.conftest import Snapshot

TEMPLATES = Path(builtins.__file__).parent / "templates"
# SHA-256 of https://www.apache.org/licenses/LICENSE-2.0.txt, which the template must match
# byte for byte. If this fails, the template was edited.
APACHE_SHA256 = "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"

MIT = {"holder": "Ada Lovelace", "year": 2026}


def test_is_a_builtin(tmp_path: Path) -> None:
    assert license_file in builtins.GENERATORS
    found = discover(tmp_path).get("license")
    assert found.generator is license_file
    assert found.source.label == "built-in"
    assert license_file.description == "Add a LICENSE file."
    assert license_file.default_templates_dir == TEMPLATES


def test_options() -> None:
    specs = {spec.name: spec for spec in option_specs(LicenseOptions)}
    assert [spec.flag for spec in specs.values()] == ["--kind", "--holder", "--year"]
    assert specs["kind"].type is Kind
    assert specs["kind"].default is Kind.MIT
    assert [kind.value for kind in Kind] == ["mit", "apache-2.0"]
    assert specs["holder"].optional and not specs["holder"].required
    assert specs["year"].optional and not specs["year"].required
    assert "mit only" in specs["holder"].help


def test_mit(tmp_path: Path, snapshot: Snapshot) -> None:
    result = joinwright.run("license", project=tmp_path, options=MIT, dry_run=False)
    assert result.changed_paths == ("LICENSE",)
    snapshot("license_mit.txt", (tmp_path / "LICENSE").read_text(encoding="utf-8"))


def test_apache_is_the_verbatim_license_text(tmp_path: Path) -> None:
    template = (TEMPLATES / "apache-2.0.txt.j2").read_bytes()
    assert hashlib.sha256(template).hexdigest() == APACHE_SHA256
    options = {"kind": Kind.APACHE}
    joinwright.run("license", project=tmp_path, options=options, dry_run=False)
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
    joinwright.run("license", project=tmp_path, options=options, dry_run=False)
    rerun = joinwright.run("license", project=tmp_path, options=options, dry_run=False)
    assert not rerun.has_changes


def test_existing_different_license_is_a_conflict(tmp_path: Path) -> None:
    (tmp_path / "LICENSE").write_text("All rights reserved.\n")
    with pytest.raises(ConflictError, match=r"^Render 'LICENSE': the file already exists"):
        joinwright.run("license", project=tmp_path, options=MIT, dry_run=False)
    assert (tmp_path / "LICENSE").read_text() == "All rights reserved.\n"


def test_switching_license_kind_updates_the_license(tmp_path: Path) -> None:
    joinwright.run("license", project=tmp_path, options=MIT, dry_run=False)
    result = joinwright.run(
        "license", project=tmp_path, options={"kind": Kind.APACHE}, dry_run=False
    )
    assert result.changed_paths == ("LICENSE",)
    assert result.warnings == (
        "updated LICENSE, which license --holder 'Ada Lovelace' --year 2026 also writes;"
        " re-run it if its output differs.",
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
        joinwright.run("license", project=tmp_path, options=options, dry_run=True)


def test_mit_matches_the_spdx_text(tmp_path: Path) -> None:
    joinwright.run("license", project=tmp_path, options=MIT, dry_run=False)
    text = (tmp_path / "LICENSE").read_text(encoding="utf-8")
    assert text.startswith("MIT License\n\nCopyright (c) 2026 Ada Lovelace\n\nPermission ")
