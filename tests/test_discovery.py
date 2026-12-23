import importlib.metadata
import sys
from pathlib import Path
from typing import Any

import pytest

from joinwright import Context, Generator, NoOptions, Plan, _builtins, generator, ops
from joinwright import _discovery as discovery_module
from joinwright._discovery import Source, _replaced_phrase, discover
from joinwright.errors import GeneratorLoadError, GeneratorNotFoundError
from tests.conftest import InstallPackage, write_local

LICENSE_PKG = """
from joinwright import generator, ops


@generator("license", description="License from a package.")
def license_file(opts, ctx):
    return [ops.CreateFile("LICENSE", "package\\n")]
"""

LICENSE_LOCAL = """
from joinwright import generator, ops


@generator("license", description="License from the project.")
def license_file(opts, ctx):
    return [ops.CreateFile("LICENSE", "project\\n")]
"""


def _builtin(name: str, description: str = "Built in.") -> Generator[NoOptions]:
    def make(opts: NoOptions, ctx: Context) -> Plan:
        return Plan([ops.CreateFile(f"{name}.txt", "builtin\n")])

    return generator(name, description=description)(make)


@pytest.fixture
def builtin_license(monkeypatch: pytest.MonkeyPatch) -> Generator[NoOptions]:
    gen = _builtin("license")
    monkeypatch.setattr(_builtins, "GENERATORS", [gen, _builtin("readme")])
    return gen


@pytest.fixture
def no_builtins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_builtins, "GENERATORS", [])


def _describe(project: Path, **kwargs: Any) -> dict[str, str]:
    found = discover(project, **kwargs).generators
    return {name: item.source.label for name, item in sorted(found.items())}


# --- sources ---------------------------------------------------------------------------


def test_no_generators_anywhere(tmp_path: Path, no_builtins: None) -> None:
    result = discover(tmp_path)
    assert result.generators == {}
    assert result.warnings() == []


def test_builtins_are_found(tmp_path: Path, builtin_license: Generator[NoOptions]) -> None:
    result = discover(tmp_path)
    assert result.get("license").generator is builtin_license
    assert _describe(tmp_path) == {"license": "built-in", "readme": "built-in"}


def test_the_shipped_builtins_are_generators() -> None:
    assert all(isinstance(gen, Generator) for gen in _builtins.GENERATORS)


def test_packages_are_found_through_entry_points(
    tmp_path: Path, no_builtins: None, install_package: InstallPackage
) -> None:
    install_package(
        "jw-licenses",
        "1.2.0",
        files={"jw_licenses.py": LICENSE_PKG},
        entry_points={"license": "jw_licenses:license_file"},
    )
    found = discover(tmp_path).get("license")
    assert found.source == Source("package", "jw-licenses 1.2.0")
    assert found.source.label == "jw-licenses 1.2.0"
    assert found.generator.description == "License from a package."


def test_project_local_generators_are_found(tmp_path: Path, no_builtins: None) -> None:
    write_local(tmp_path, "license.py", LICENSE_LOCAL)
    write_local(
        tmp_path,
        "docs.py",
        """
        from __future__ import annotations

        from dataclasses import dataclass

        from joinwright import Context, generator, ops


        @dataclass
        class ChangelogOptions:
            version: str = "0.1.0"


        @generator("changelog", options=ChangelogOptions)
        def changelog(opts: ChangelogOptions, ctx: Context) -> list[ops.CreateFile]:
            return [ops.CreateFile("CHANGELOG.md", opts.version)]


        @generator("readme")
        def readme(opts, ctx):
            return []


        alias = readme
        """,
    )
    assert _describe(tmp_path) == {
        "changelog": "project: .joinwright/generators/docs.py",
        "license": "project: .joinwright/generators/license.py",
        "readme": "project: .joinwright/generators/docs.py",
    }
    assert not (tmp_path / ".joinwright" / "generators" / "__pycache__").exists()


def test_imported_generators_are_not_project_local(
    tmp_path: Path, builtin_license: Generator[NoOptions]
) -> None:
    write_local(
        tmp_path,
        "reexport.py",
        "from joinwright._builtins import GENERATORS as G\nlic = G[0]\n",
    )
    result = discover(tmp_path)
    assert result.get("license").source.kind == "builtin"
    assert result.warnings() == []


def test_local_generators_can_be_skipped(tmp_path: Path, no_builtins: None) -> None:
    write_local(tmp_path, "license.py", LICENSE_LOCAL)
    assert _describe(tmp_path, local=False) == {}


def test_non_python_files_are_ignored(tmp_path: Path, no_builtins: None) -> None:
    write_local(tmp_path, "notes.txt", "not python")
    (tmp_path / ".joinwright" / "generators" / "templates").mkdir()
    assert discover(tmp_path).generators == {}


# --- precedence and warnings -----------------------------------------------------------


def test_later_sources_win_and_warn(
    tmp_path: Path, builtin_license: Generator[NoOptions], install_package: InstallPackage
) -> None:
    install_package(
        "jw-licenses",
        "1.2.0",
        files={"jw_licenses.py": LICENSE_PKG},
        entry_points={"license": "jw_licenses:license_file"},
    )
    result = discover(tmp_path)
    assert result.get("license").source.kind == "package"
    assert [found.source.kind for found in result.replaced["license"]] == ["builtin"]
    assert result.warnings() == [
        "generator 'license' from jw-licenses 1.2.0 replaces the built-in one."
    ]

    write_local(tmp_path, "license.py", LICENSE_LOCAL)
    result = discover(tmp_path)
    assert result.get("license").generator.description == "License from the project."
    assert result.warnings() == [
        "generator 'license' from .joinwright/generators/license.py replaces"
        " the ones from jw-licenses 1.2.0 and the built-in one."
    ]
    assert result.warnings("license", running=True) == [
        "running 'license' from .joinwright/generators/license.py, which replaces"
        " the ones from jw-licenses 1.2.0 and the built-in one."
    ]


def test_warnings_are_scoped_to_the_requested_name(
    tmp_path: Path, builtin_license: Generator[NoOptions]
) -> None:
    write_local(tmp_path, "license.py", LICENSE_LOCAL)
    result = discover(tmp_path)
    expected = (
        "generator 'license' from .joinwright/generators/license.py replaces the built-in one."
    )
    assert result.warnings() == [expected]
    assert result.warnings("license") == [expected]
    assert result.warnings("readme") == []
    assert result.warnings("readme", running=True) == []


def test_replaced_phrase() -> None:
    builtin = Source("builtin")
    package = Source("package", "pkg 1.0")
    other = Source("package", "other 2.0")
    assert _replaced_phrase([builtin]) == "the built-in one"
    assert _replaced_phrase([package]) == "the one from pkg 1.0"
    assert _replaced_phrase([builtin, package]) == "the ones from pkg 1.0 and the built-in one"
    assert _replaced_phrase([package, other]) == "the ones from pkg 1.0 and other 2.0"


def test_source_labels() -> None:
    assert Source("builtin").label == "built-in"
    assert Source("builtin").origin == "built-in"
    assert Source("package", "pkg 1.0").label == "pkg 1.0"
    assert Source("project", ".joinwright/generators/a.py").label == (
        "project: .joinwright/generators/a.py"
    )
    assert Source("project", ".joinwright/generators/a.py").origin == ".joinwright/generators/a.py"


# --- duplicates ------------------------------------------------------------------------


def test_the_same_name_twice_in_one_source_is_an_error(tmp_path: Path, no_builtins: None) -> None:
    write_local(tmp_path, "a.py", LICENSE_LOCAL)
    write_local(tmp_path, "b.py", LICENSE_LOCAL)
    result = discover(tmp_path)
    assert "license" not in result.generators
    assert result.warnings() == [
        "skipping generator 'license': it is defined twice, in"
        " .joinwright/generators/a.py and .joinwright/generators/b.py."
    ]
    with pytest.raises(GeneratorLoadError, match=r"defined twice, .*; rename or remove one"):
        result.get("license")


def test_two_packages_with_the_same_name_are_an_error(
    tmp_path: Path, no_builtins: None, install_package: InstallPackage
) -> None:
    for dist in ["jw-a", "jw-b"]:
        module = dist.replace("-", "_")
        install_package(
            dist,
            files={f"{module}.py": LICENSE_PKG},
            entry_points={"license": f"{module}:license_file"},
        )
    with pytest.raises(GeneratorLoadError, match=r"defined twice, in jw-a 1.0.0 and jw-b 1.0.0"):
        discover(tmp_path).get("license")


# --- broken packages and files ---------------------------------------------------------


def test_broken_packages_are_skipped_with_a_warning(
    tmp_path: Path, builtin_license: Generator[NoOptions], install_package: InstallPackage
) -> None:
    install_package(
        "jw-broken",
        "0.1.0",
        files={"jw_broken.py": "import jw_no_such_module\n"},
        entry_points={"yaml-config": "jw_broken:gen"},
    )
    result = discover(tmp_path)
    assert result.warnings() == [
        "skipping generator 'yaml-config' from jw-broken 0.1.0:"
        " ModuleNotFoundError: No module named 'jw_no_such_module'."
    ]
    assert result.warnings("license") == []
    assert result.get("license").generator is builtin_license
    with pytest.raises(
        GeneratorLoadError,
        match=r"generator 'yaml-config' from jw-broken 0.1.0 could not be loaded: ModuleNotFound",
    ):
        result.get("yaml-config")


def test_scoped_discovery_imports_only_packages_providing_the_name(
    tmp_path: Path, builtin_license: Generator[NoOptions], install_package: InstallPackage
) -> None:
    install_package(
        "jw-broken",
        files={"jw_broken.py": "import jw_no_such_module\n"},
        entry_points={"yaml-config": "jw_broken:gen"},
    )
    result = discover(tmp_path, name="license")
    assert "jw_broken" not in sys.modules
    assert result.warnings() == []
    assert "yaml-config" in result.known_names


def test_entry_point_to_something_else_is_skipped(
    tmp_path: Path, no_builtins: None, install_package: InstallPackage
) -> None:
    install_package(
        "jw-odd", files={"jw_odd.py": "thing = 42\n"}, entry_points={"odd": "jw_odd:thing"}
    )
    result = discover(tmp_path)
    assert result.warnings() == [
        "skipping 'odd' from jw-odd 1.0.0: entry point 'jw_odd:thing' points at"
        " a 'int' object, not a generator."
    ]
    with pytest.raises(GeneratorLoadError, match=r"'odd' from jw-odd 1.0.0 can't be used"):
        result.get("odd")


def test_entry_point_name_must_match_the_generator(
    tmp_path: Path, no_builtins: None, install_package: InstallPackage
) -> None:
    install_package(
        "jw-licenses",
        files={"jw_licenses.py": LICENSE_PKG},
        entry_points={"lic": "jw_licenses:license_file"},
    )
    result = discover(tmp_path)
    assert result.generators == {}
    assert result.warnings() == [
        "skipping generator 'license' from jw-licenses 1.0.0: its entry point is named 'lic',"
        " but the generator is named 'license'."
    ]


def test_entry_point_without_a_distribution(
    tmp_path: Path, no_builtins: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry_point = importlib.metadata.EntryPoint("broken", "jw_nowhere:gen", "joinwright.generators")
    monkeypatch.setattr(discovery_module, "_entry_points", lambda: [entry_point])
    assert discover(tmp_path).warnings() == [
        "skipping generator 'broken' from jw_nowhere: ModuleNotFoundError:"
        " No module named 'jw_nowhere'."
    ]


def test_broken_local_files_are_always_reported(
    tmp_path: Path, builtin_license: Generator[NoOptions]
) -> None:
    write_local(tmp_path, "docs.py", "def broken(:\n")
    write_local(tmp_path, "other.py", "raise RuntimeError('boom')\n")
    result = discover(tmp_path)
    warnings = result.warnings("license")
    assert len(warnings) == 2
    assert warnings[0].startswith("could not load .joinwright/generators/docs.py: SyntaxError:")
    assert warnings[1] == "could not load .joinwright/generators/other.py: RuntimeError: boom."
    assert result.get("license").generator is builtin_license
    assert not any(name.endswith("_other") for name in sys.modules if "joinwright_local" in name)


# --- not found -------------------------------------------------------------------------


def test_unknown_name_suggests_a_close_one(
    tmp_path: Path, builtin_license: Generator[NoOptions], install_package: InstallPackage
) -> None:
    install_package(
        "jw-router", files={"jw_router.py": ""}, entry_points={"fastapi-router": "jw_router:gen"}
    )
    result = discover(tmp_path, name="licence")
    with pytest.raises(
        GeneratorNotFoundError, match=r"^no generator named 'licence'\. Did you mean 'license'\?$"
    ):
        result.get("licence")
    # Suggestions include packages that weren't imported.
    with pytest.raises(GeneratorNotFoundError, match=r"Did you mean 'fastapi-router'\?"):
        discover(tmp_path, name="fastapi-ruoter").get("fastapi-ruoter")


def test_unknown_name_without_suggestions(tmp_path: Path, no_builtins: None) -> None:
    with pytest.raises(GeneratorNotFoundError, match=r"^no generator named 'zzz'\.$"):
        discover(tmp_path).get("zzz")


def test_unknown_name_mentions_broken_local_files(tmp_path: Path, no_builtins: None) -> None:
    write_local(tmp_path, "docs.py", "raise RuntimeError('boom')\n")
    with pytest.raises(
        GeneratorNotFoundError,
        match=r"It may be defined in a file that failed to load:"
        r" \.joinwright/generators/docs\.py \(RuntimeError: boom\)",
    ):
        discover(tmp_path).get("changelog")


def test_unchanged_local_files_are_reused(tmp_path: Path, no_builtins: None) -> None:
    write_local(tmp_path, "license.py", LICENSE_LOCAL)
    first = discover(tmp_path).get("license").generator
    assert discover(tmp_path).get("license").generator is first
    write_local(tmp_path, "license.py", LICENSE_LOCAL.replace("the project", "the edited project"))
    edited = discover(tmp_path).get("license").generator
    assert edited is not first
    assert edited.description == "License from the edited project."


def test_a_broken_local_file_is_what_to_fix(tmp_path: Path, no_builtins: None) -> None:
    write_local(tmp_path, "a.py", "import sys\nsys.exit(3)\n")  # it must not end joinwright
    with pytest.raises(GeneratorNotFoundError, match=r"a\.py \(SystemExit: 3\)") as exc_info:
        discover(tmp_path).get("a")
    assert exc_info.value.hint == "Fix that file and run again."
    write_local(tmp_path, "b.py", "import nope\n")
    with pytest.raises(GeneratorNotFoundError) as exc_info:
        discover(tmp_path).get("a")
    assert exc_info.value.hint == "Fix those files and run again."


def test_a_local_file_without_a_generator(tmp_path: Path, no_builtins: None) -> None:
    write_local(tmp_path, "add_route.py", "def add_route(opts, ctx):\n    return []\n")
    with pytest.raises(
        GeneratorNotFoundError,
        match=r"^no generator named 'add-route'\. \.joinwright/generators/add_route\.py defines"
        r" no generator\.$",
    ) as exc_info:
        discover(tmp_path).get("add-route")
    assert exc_info.value.hint == "Put @generator('add-route') above its function."
    with pytest.raises(GeneratorNotFoundError) as exc_info:  # the file's own spelling
        discover(tmp_path).get("add_route")
    assert exc_info.value.hint == "Put @generator('add-route') above its function."
    with pytest.raises(GeneratorNotFoundError, match=r"^no generator named 'zzz'\.$"):
        discover(tmp_path).get("zzz")
