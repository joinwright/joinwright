"""The pre-commit hook, installed by pre-commit from this checkout (ADR-0035)."""

import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from joinwright import Plan, execute, ops
from joinwright._manifest import MANIFEST_PATH

ROOT = Path(__file__).parent.parent
HOOK_FILES = (".pre-commit-hooks.yaml", "pyproject.toml", "README.md", "LICENSE", "src")


def _offline() -> bool:
    """Whether PyPI, which the hook's own environment is installed from, can't be reached."""
    try:
        socket.create_connection(("pypi.org", 443), timeout=3).close()
    except OSError:
        return "CI" not in os.environ  # there it has to run
    return False


class Repo:
    def __init__(self, root: Path, env: dict[str, str]) -> None:
        self.root = root
        self._env = env
        root.mkdir(exist_ok=True)
        self.git("init", "-q")

    def git(self, *args: str, code: int = 0) -> str:
        done = subprocess.run(
            ["git", *args],
            cwd=self.root,
            env=self._env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert done.returncode == code, done.stdout
        return done.stdout

    def commit(self, code: int = 0) -> str:
        self.git("add", "-A")
        return self.git("commit", "-q", "-m", "x", code=code)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
@pytest.mark.skipif(_offline(), reason="needs PyPI")
def test_the_hook(tmp_path: Path) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env |= {
        "PRE_COMMIT_HOME": str(tmp_path / "cache"),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        **{f"GIT_{who}_NAME": "Test" for who in ("AUTHOR", "COMMITTER")},
        **{f"GIT_{who}_EMAIL": "test@example.com" for who in ("AUTHOR", "COMMITTER")},
    }
    checkout = Repo(tmp_path / "joinwright", env)
    for name in HOOK_FILES:
        source = ROOT / name
        copy = shutil.copytree if source.is_dir() else shutil.copy
        copy(source, checkout.root / name)
    checkout.commit()

    project = Repo(tmp_path / "project", env)
    (project.root / ".pre-commit-config.yaml").write_text(
        f"repos:\n  - repo: {checkout.root.as_posix()}\n"
        f"    rev: {checkout.git('rev-parse', 'HEAD').strip()}\n"
        "    hooks:\n      - id: joinwright-status\n"
        '        additional_dependencies: ["joinwright[yaml]"]\n'
    )
    (project.root / "ci.yml").write_text("a: 1\n")
    plan = Plan([ops.CreateFile("a.txt", "a\n"), ops.SetKey("ci.yml", "b", 2)])
    execute(plan, project.root, dry_run=False, generator="gen")
    subprocess.run(
        [sys.executable, "-m", "pre_commit", "install"], cwd=project.root, env=env, check=True
    )
    project.commit()  # installs the hook's environment

    (project.root / "a.txt").write_text("mine\n")
    assert "1 file changed by hand." in project.commit(code=1)
    project.git("checkout", "HEAD", "--", "a.txt")

    (project.root / "a.txt").unlink()  # a commit that only deletes a file
    assert "1 file deleted." in project.commit(code=1)
    execute(plan, project.root, dry_run=False, generator="gen")  # a run notes it
    project.commit()

    manifest = project.root / MANIFEST_PATH  # a commit that only changes the manifest
    manifest.write_text(manifest.read_text().replace("removed = true\n", ""))
    assert "1 file deleted." in project.commit(code=1)
