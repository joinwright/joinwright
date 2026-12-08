"""Re-running a generator against the manifest: ADR-0017's rules for generated files.

The engine creates one :class:`Regeneration` per run that uses the manifest. Each
``CreateFile`` or ``Render`` goes through :meth:`Regeneration.create`, which compares the
recorded hash, the file on disk and the new output (rows F1 to F8), writes to the workspace
or collects a hand edit or conflict, and keeps the records up to date. :meth:`check`
stops the run if anything was collected; :meth:`finish` returns the new manifest.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

from joinwright.backends.base import BackendRegistry
from joinwright.errors import ConflictError, HandEditError, PlanError
from joinwright.manifest import (
    MANIFEST_PATH,
    FileRecord,
    Manifest,
    RunKey,
    hash_text,
    loads,
    sorted_runs,
)
from joinwright.workspace import Workspace

__all__ = ["Kept", "OnHandEdit", "Regeneration", "Skipped"]

OnHandEdit = Literal["stop", "keep", "overwrite"]
"""What a run does with files changed by hand: stop, keep them, or overwrite them."""

_REFORMATTED = " (only reformatted: same code and comments)"


@dataclass(frozen=True)
class Kept:
    """Something a run left as it is instead of writing its new version (``--keep``).

    Args:
        path: The file, relative to the project root.
        what: ``"file"`` for a generated file.
        reason: Why, e.g. ``"changed by hand"``.
    """

    path: str
    what: str
    reason: str


@dataclass(frozen=True)
class Skipped:
    """Something a run didn't write because it was removed by hand (``--restore`` writes it).

    Args:
        path: The file, relative to the project root.
        what: ``"file"`` for a generated file.
        reason: Why, e.g. ``"deleted by hand"``.
    """

    path: str
    what: str
    reason: str


@dataclass(frozen=True)
class _Conflict:
    path: str
    message: str
    hint: str
    note: str = ""


class Regeneration:
    """The manifest's view of one run.

    Args:
        workspace: The run's workspace; the manifest is read from it.
        run: The run's key, recorded on everything it writes.
        on_hand_edit: What to do with files changed by hand.
        restore: Whether to write files that were deleted by hand again.
        registry: Returns the edit backends, to recognize reformatting.

    Raises:
        ManifestError: if the manifest can't be read.
    """

    def __init__(
        self,
        workspace: Workspace,
        run: RunKey,
        *,
        on_hand_edit: OnHandEdit,
        restore: bool,
        registry: Callable[[], BackendRegistry],
    ) -> None:
        self._workspace = workspace
        self._run = run
        self._on_hand_edit = on_hand_edit
        self._restore = restore
        self._registry = registry
        text = workspace.read(MANIFEST_PATH)
        self.old = loads(text) if text is not None else Manifest()
        self._files = dict(self.old.files)
        self._produced: dict[str, str] = {}  # path -> the content the plan's first op gave it
        self._skipped_paths: set[str] = set()
        self._claims: dict[str, bool] = {}  # path -> whether this run replaces other runs
        self._hand_edits: list[tuple[str, bool]] = []
        self._conflicts: list[_Conflict] = []
        self.kept: list[Kept] = []
        self.skipped: list[Skipped] = []
        self.warnings: list[str] = []
        self.adopted = 0

    def create(self, op_name: str, path: str, content: str) -> None:
        """Apply ``CreateFile``/``Render`` of ``content`` (formatted, ``\\n`` endings)."""
        workspace = self._workspace
        real = workspace.real_path(path)
        if real == MANIFEST_PATH:
            raise PlanError(f"{op_name} {path!r}: joinwright writes {MANIFEST_PATH} itself")
        existing = workspace.read(real)
        if real in self._produced:  # a second op in the plan for the same file
            if self._produced[real] != content:
                raise ConflictError(
                    f"{op_name} {path!r}: the plan already creates the file with different content"
                )
            return
        self._produced[real] = content
        record = self._files.get(real)
        if record is None:
            self._new(op_name, path, real, existing, content)
        elif existing is None:
            self._deleted(real, record, content)
        elif existing == content:  # F4, F6: the file is what the run would write
            self._claim(real)
        elif hash_text(existing) == record.hash:
            self._update(op_name, path, real, record, content)
        else:
            self._changed(real, record, existing, content)

    def _new(self, op_name: str, path: str, real: str, existing: str | None, new: str) -> None:
        if existing is None:  # F1
            self._write(real, new)
        elif existing == new:  # F2: adopt it
            self._claim(real)
            self.adopted += 1
        elif self._on_hand_edit == "overwrite":  # F3
            self._write(real, new, replace_runs=True)
        else:
            alias = f" ({path!r} is a link to {real!r})" if real != path else ""
            self._conflicts.append(
                _Conflict(
                    real,
                    f"{op_name} {path!r}: the file already exists with different"
                    f" content{alias}, and joinwright won't overwrite it.",
                    f"Move or delete {path} and run again, or run with --overwrite to replace it.",
                )
            )

    def _deleted(self, real: str, record: FileRecord, new: str) -> None:
        if self._restore:  # F8 with --restore
            self._write(real, new)
            return
        self.skipped.append(Skipped(real, "file", "deleted by hand"))
        self._skipped_paths.add(real)
        if not record.removed:  # warn once; a real run records the mark
            self.warnings.append(
                f"skipped {real}, deleted by hand. Run with --restore to create it again."
            )
        self._files[real] = replace(record, removed=True, stale=False)

    def _update(self, op_name: str, path: str, real: str, record: FileRecord, new: str) -> None:
        others = [run for run in record.runs if run != self._run]
        foreign = [run for run in others if run.generator != self._run.generator]
        if not foreign or self._on_hand_edit == "overwrite":  # F5: regenerate it
            # The other runs wrote the old content, so only this run wrote the new one.
            self._write(real, new, replace_runs=True)
            if others and not foreign:
                runs = " and ".join(run.describe() for run in others)
                self.warnings.append(f"updated {real}, last written by {runs}.")
        else:
            owner = foreign[0].describe()
            self._conflicts.append(
                _Conflict(
                    real,
                    f"{op_name} {path!r}: the file was generated by {owner}, and this run's"
                    " output differs.",
                    "Run with --overwrite to replace it with this run's output.",
                    note=f" (generated by {owner})",
                )
            )

    def skips(self, path: str) -> bool:
        """Whether the run skipped ``path`` as deleted by hand, so its edits are skipped too."""
        return self._workspace.real_path(path) in self._skipped_paths

    def _changed(self, real: str, record: FileRecord, existing: str, new: str) -> None:
        if self._on_hand_edit == "overwrite":  # F7
            self._write(real, new, replace_runs=True)
        elif self._on_hand_edit == "keep":
            self.kept.append(Kept(real, "file", "changed by hand"))
            self.warnings.append(
                f"kept {real} as changed by hand; joinwright's new version wasn't written."
            )
            self._files[real] = replace(record, removed=False, stale=False)
        else:
            self._hand_edits.append((real, self._equivalent(real, existing, new)))

    def _equivalent(self, path: str, a: str, b: str) -> bool:
        for backend in self._registry().backends_for(path):
            equivalent = getattr(backend, "equivalent", None)
            if callable(equivalent):
                return bool(equivalent(a, b))
        return False

    def _write(self, real: str, text: str, *, replace_runs: bool = False) -> None:
        self._workspace.write(real, text)
        self._claim(real, replace_runs=replace_runs)

    def _claim(self, real: str, *, replace_runs: bool = False) -> None:
        self._claims[real] = replace_runs

    def check(self) -> None:
        """Stop the run if it found hand edits or conflicts, listing them all.

        Raises:
            HandEditError: if a file was changed by hand (with any conflicts).
            ConflictError: if there are only conflicts.
        """
        hand, conflicts = self._hand_edits, self._conflicts
        if not hand and not conflicts:
            return
        if not hand and len(conflicts) == 1:
            raise ConflictError(conflicts[0].message, hint=conflicts[0].hint)
        lines = []
        if hand:
            one = len(hand) == 1
            lines.append(
                f"{_files(len(hand))} {'was' if one else 'were'} changed by hand since"
                f" joinwright wrote {'it' if one else 'them'}, and the new output differs:"
            )
            lines += [f"  {path}{_REFORMATTED if same else ''}" for path, same in hand]
        if conflicts:
            one = len(conflicts) == 1
            lines.append(
                f"{_files(len(conflicts))} already {'exists' if one else 'exist'} with"
                " different content that this generator didn't write:"
            )
            lines += [f"  {conflict.path}{conflict.note}" for conflict in conflicts]
        lines.append("Nothing was written.")
        message = "\n".join(lines)
        if not hand:
            raise ConflictError(
                message,
                hint="Move or delete them and run again, or run with --overwrite to replace them.",
            )
        it = "it" if len(hand) == 1 else "them"
        if all(same for _, same in hand) and not conflicts:
            hint = (
                "Configure [tool.joinwright.format] so joinwright formats its output the"
                " same way, then run again; or run with --overwrite or --keep."
            )
        elif conflicts:  # --keep doesn't resolve conflicts, so don't offer it alone
            hint = (
                "Run with --dry-run --overwrite to see what would replace them; then"
                " --overwrite to replace them. (--keep would leave the hand edits, but not"
                " the other files.)"
            )
        else:
            as_it_is = "as it is" if it == "it" else "as they are"
            hint = (
                f"Run with --dry-run --overwrite to see what would replace {it}; then"
                f" --overwrite to replace {it}, or --keep to leave {it} {as_it_is}."
            )
        raise HandEditError(
            message,
            paths=tuple(path for path, _ in hand),
            conflicts=tuple(conflict.path for conflict in conflicts),
            hint=hint,
        )

    def finish(self) -> Manifest:
        """Return the manifest after the run: new hashes, runs and marks.

        Call after every operation and formatting, so hashes are of the final text.
        """
        files = self._files
        for real, replace_runs in self._claims.items():
            text = self._workspace.read(real)
            assert text is not None  # claimed files exist
            old = files.get(real)
            runs = {self._run} if replace_runs or old is None else {*old.runs, self._run}
            files[real] = FileRecord(real, hash_text(text), sorted_runs(runs))
        for path, record in list(files.items()):
            if self._run not in record.runs or path in self._produced:
                continue
            others = tuple(run for run in record.runs if run != self._run)
            if others:  # another run still writes it
                files[path] = replace(record, runs=others)
            elif not record.stale:
                self.warnings.append(f"{path} is no longer generated by {self._run.describe()}.")
                files[path] = replace(record, stale=True)
        return Manifest(files)


def _files(count: int) -> str:
    return f"{count} file" if count == 1 else f"{count} files"
