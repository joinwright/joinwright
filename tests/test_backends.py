"""The edit backend registry, and backends from installed packages."""

import importlib.metadata
from dataclasses import dataclass

import pytest

from joinwright import Operation, ops
from joinwright.anchors import Anchor, Module
from joinwright.backends import EditBackend
from joinwright.backends._base import ENTRY_POINT_GROUP, BackendRegistry, default_registry
from joinwright.backends._python_cst import PythonBackend
from joinwright.errors import BackendError, UnsupportedOperationError
from tests.conftest import InstallPackage


@dataclass(frozen=True)
class Shout(Operation):
    path: str


class ShoutBackend:
    """Uppercases text files; supports only Shout."""

    name = "shout"
    extensions = (".txt", ".py")

    def supports(self, op: Operation) -> bool:
        return isinstance(op, Shout)

    def apply(self, source: str, op: Operation) -> str:
        return source.upper()

    def validate(self, source: str, path: str) -> None:
        pass


class _OwnAnchor(Anchor):
    """An anchor of a package's own, which no built-in backend knows."""


def test_builtin_backends_come_first() -> None:
    registry = BackendRegistry([PythonBackend(), ShoutBackend()], entry_points=False)
    assert registry.backend_for(ops.AddImport("a.py", "os")).name == "python"
    assert registry.backend_for(Shout("a.py")).name == "shout"
    assert registry.backend_for(Shout("notes.txt")).name == "shout"


def test_unsupported_operations_list_what_was_tried() -> None:
    registry = BackendRegistry([PythonBackend(), ShoutBackend()], entry_points=False)
    with pytest.raises(
        UnsupportedOperationError,
        match=r"^AddImport 'a.txt': no edit backend supports AddImport on .txt files"
        r" \(tried: shout\)$",
    ):
        registry.backend_for(ops.AddImport("a.txt", "os"))
    with pytest.raises(
        UnsupportedOperationError,
        match=r"^Shout 'Makefile': no edit backend handles files without an extension"
        r" \(backends handle: .py, .pyi, .txt\)$",
    ):
        registry.backend_for(Shout("Makefile"))


def test_the_default_registry_has_the_python_backend() -> None:
    backend = default_registry().backend_for(ops.AddImport("a.pyi", "os"))
    assert isinstance(backend, PythonBackend)
    assert isinstance(backend, EditBackend)


SHOUT = """
import importlib.metadata
from dataclasses import dataclass

from joinwright import Operation


@dataclass(frozen=True)
class Shout(Operation):
    path: str


class ShoutBackend:
    name = "shout"
    extensions = (".txt",)

    def supports(self, op):
        return isinstance(op, Shout)

    def apply(self, source, op):
        return source.upper()

    def validate(self, source, path):
        pass


INSTANCE = ShoutBackend()
NOT_A_BACKEND = object()


class BadExtensions(ShoutBackend):
    extensions = ("txt",)
"""


@pytest.mark.parametrize("target", ["shout_pkg:ShoutBackend", "shout_pkg:INSTANCE"])
def test_backends_from_installed_packages(install_package: InstallPackage, target: str) -> None:
    install_package(
        "joinwright-shout",
        "0.2.0",
        files={"shout_pkg.py": SHOUT},
        entry_points={"shout": target},
        group=ENTRY_POINT_GROUP,
    )
    from shout_pkg import Shout as PluginShout  # type: ignore[import-not-found]

    backend = default_registry().backend_for(PluginShout("notes.txt"))
    assert backend.name == "shout"
    assert backend.apply("hi", PluginShout("notes.txt")) == "HI"


@pytest.mark.parametrize(
    ("target", "message"),
    [
        (
            "shout_pkg:MISSING",
            r"^can't load the edit backend entry point 'shout' \(shout_pkg:MISSING\) from"
            r" joinwright-shout 0.2.0: AttributeError: ",
        ),
        (
            "shout_pkg:NOT_A_BACKEND",
            r"^entry point 'shout' \(shout_pkg:NOT_A_BACKEND\) from joinwright-shout 0.2.0"
            r" isn't an edit backend: it needs name, extensions",
        ),
        ("shout_pkg:BadExtensions", r"isn't an edit backend"),
    ],
)
def test_broken_backend_packages(
    install_package: InstallPackage, target: str, message: str
) -> None:
    install_package(
        "joinwright-shout",
        "0.2.0",
        files={"shout_pkg.py": SHOUT},
        entry_points={"shout": target},
        group=ENTRY_POINT_GROUP,
    )
    registry = default_registry()
    # Built-in backends don't need the entry points, so nothing is loaded for them.
    assert registry.backend_for(ops.AddImport("a.py", "os")).name == "python"
    with pytest.raises(BackendError, match=message):
        registry.backend_for(Shout("notes.txt"))


def test_entry_points_without_a_distribution(monkeypatch: pytest.MonkeyPatch) -> None:
    entry_point = importlib.metadata.EntryPoint("shout", "no_such_module:X", ENTRY_POINT_GROUP)
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda group: [entry_point])
    with pytest.raises(BackendError, match=r"\(no_such_module:X\) from an unknown package"):
        default_registry().backend_for(Shout("notes.txt"))


def test_backends_for_a_path() -> None:
    registry = BackendRegistry([PythonBackend(), ShoutBackend()], entry_points=False)
    assert [backend.name for backend in registry.backends_for("a/b.py")] == ["python", "shout"]
    assert [backend.name for backend in registry.backends_for("notes.txt")] == ["shout"]
    assert registry.backends_for("Makefile") == []


@pytest.mark.parametrize(
    ("op", "hint"),
    [
        (
            ops.InsertInto("a.toml", Module(), "x = 1"),
            "For .toml files, use SetKey, AppendToArray or AddDependency.",
        ),
        (ops.AddDependency("a.json", "x"), "For .json files, use SetKey or AppendToArray."),
        (ops.SetKey("a.ts", "x", 1), "For .ts files, use AddImport, InsertInto or AppendToList."),
        (ops.SetKey("a.rb", "x", 1), "To edit part of any other text file, use ReplaceRegion."),
        (Shout("a.py"), None),
        (ops.InsertInto("a.py", _OwnAnchor(), "x", position="after"), None),
    ],
)
def test_hints_for_operations_on_other_files(op: Operation, hint: str | None) -> None:
    with pytest.raises(UnsupportedOperationError) as exc_info:
        default_registry().backend_for(op)
    assert exc_info.value.hint == hint
