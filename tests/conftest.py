import importlib
import importlib.metadata
import sys
import textwrap
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from hypothesis import settings

from joinwright import _discovery

SNAPSHOTS = Path(__file__).parent / "snapshots"
"""Files compared with ``joinwright.testing.assert_snapshot``."""

# No time limit per example: on a busy machine, one that takes 2 ms can take over the default
# 200 ms, and the test fails at random. Hypothesis's other settings, e.g. in CI, stay.
settings.register_profile("joinwright", parent=settings.default, deadline=None)
settings.load_profile("joinwright")


@pytest.fixture(autouse=True)
def hide_example_plugin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide examples/joinwright-fastapi, which is installed in the development environment.

    The tests here say which generators are installed (see ``install_package``); the
    plugin's own tests cover finding it.
    """
    find = _discovery._entry_points

    def without_example() -> list[importlib.metadata.EntryPoint]:
        return [e for e in find() if e.module != "joinwright_fastapi.router"]

    monkeypatch.setattr(_discovery, "_entry_points", without_example)


InstallPackage = Callable[..., None]


@pytest.fixture
def install_package(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Iterator[InstallPackage]:
    """Install a fake distribution with entry points (``joinwright.generators`` by default).

    Writes the given files and a ``<dist>-<version>.dist-info`` directory into a temporary
    directory on ``sys.path``, so ``importlib.metadata`` finds it like a real package.
    Modules imported from it are removed from ``sys.modules`` afterwards.
    """
    site = tmp_path_factory.mktemp("site-packages")
    monkeypatch.syspath_prepend(str(site))
    top_level: set[str] = set()

    def install(
        dist: str,
        version: str = "1.0.0",
        *,
        files: dict[str, str],
        entry_points: dict[str, str],
        group: str = "joinwright.generators",
    ) -> None:
        for relative, source in files.items():
            path = site / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(source), encoding="utf-8")
            top_level.add(Path(relative).parts[0].removesuffix(".py"))
        info = site / f"{dist.replace('-', '_')}-{version}.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(
            f"Metadata-Version: 2.1\nName: {dist}\nVersion: {version}\n", encoding="utf-8"
        )
        lines = "".join(f"{name} = {value}\n" for name, value in entry_points.items())
        (info / "entry_points.txt").write_text(f"[{group}]\n{lines}", encoding="utf-8")
        importlib.invalidate_caches()

    yield install
    for module in list(sys.modules):
        if module.split(".")[0] in top_level:
            del sys.modules[module]


def no_longer_generated(generators: str, *lines: str) -> str:
    """The warning of a run that no longer generates ``lines``."""
    one = len(lines) == 1
    listed = "".join(f"  {line}\n" for line in lines)
    return (
        f"{generators} no longer generates {'this' if one else 'these'}, and"
        f" {"it's" if one else "they're"} still in the project:\n{listed}"
        f"To remove {'it' if one else 'them'}, run 'joinwright prune' (--dry-run shows what it"
        " does)."
    )


def write_local(project: Path, filename: str, source: str) -> Path:
    """Write a project-local generator file into ``project/.joinwright/generators/``."""
    path = project / ".joinwright" / "generators" / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path
