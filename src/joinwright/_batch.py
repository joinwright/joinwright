"""What the runs of one ``joinwright regenerate`` know about each other (ADR-0031)."""

from collections.abc import Callable
from dataclasses import dataclass, field

from joinwright._manifest import Manifest, RunKey

__all__ = ["Batch"]


@dataclass
class Batch:
    """The state that the repeated runs share.

    Args:
        start: The manifest before the first of them.
        original: Returns a file's text before the first of them.
        waiting: The recorded runs whose turn hasn't come yet.
        current: The recorded run being repeated.
        step: How many runs have been repeated, this one included.
        last: In which step each run was repeated last.
        previous: The current run's last step, if it's repeated once more.
        rewritten: The files that were there and that a run replaced, and in which step.
        made: The text each run wanted in the files it creates. A run that's repeated once more
            leaves them alone, since others may have edited them since.
    """

    start: Manifest
    original: Callable[[str], str | None]
    waiting: set[RunKey]
    current: RunKey
    step: int = 0
    last: dict[RunKey, int] = field(default_factory=dict)
    previous: int | None = None
    rewritten: dict[str, int] = field(default_factory=dict)
    made: dict[tuple[RunKey, str], str] = field(default_factory=dict)

    def begin(self, run: RunKey) -> None:
        """Start repeating ``run``."""
        self.waiting.discard(run)
        self.current = run
        self.step += 1
        self.previous = self.last.get(run)
        self.last[run] = self.step

    def rewritten_since(self, run: RunKey, path: str) -> bool:
        """Whether another run replaced the file after ``run`` was repeated."""
        return self.rewritten.get(path, 0) > self.last[run]

    def held_file(self, path: str) -> bool:
        """Whether the current run was recorded for the file before the first run."""
        record = self.start.files.get(path)
        return record is not None and self.current in record.runs
