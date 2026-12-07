import os
from collections.abc import Callable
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
