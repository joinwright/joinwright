import importlib
import os
import sys
import textwrap
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

SNAPSHOTS = Path(__file__).parent / "snapshots"
UPDATE_ENV = "JOINWRIGHT_UPDATE_SNAPSHOTS"

Snapshot = Callable[[str, str], None]


@pytest.fixture
def snapshot() -> Snapshot:
    """Compare text with ``tests/snapshots/<name>``.

    Set JOINWRIGHT_UPDATE_SNAPSHOTS=1 to write the snapshots instead. Only do that
    deliberately, and review the resulting changes.
    """

    def check(name: str, actual: str) -> None:
        path = SNAPSHOTS / name
        if os.environ.get(UPDATE_ENV):
            path.write_text(actual, encoding="utf-8", newline="")
        assert path.exists(), f"missing snapshot {name}; run with {UPDATE_ENV}=1 to create it"
        assert actual == path.read_text(encoding="utf-8", newline="")

    return check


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


def write_local(project: Path, filename: str, source: str) -> Path:
    """Write a project-local generator file into ``project/.joinwright/generators/``."""
    path = project / ".joinwright" / "generators" / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path
