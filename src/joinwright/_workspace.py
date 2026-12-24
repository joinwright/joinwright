"""An in-memory view of the project's files.

The engine applies operations to a :class:`Workspace`, never to the disk directly. Files
are read lazily, the first time an operation touches them. Nothing is written until
:meth:`Workspace.commit`, so a dry run and a real run share the same code path.

Text handling:

- Files are read and written as UTF-8. A byte order mark, if present, is kept.
- Inside the workspace, line endings are always ``\\n`` (see :func:`normalize_newlines`).
  When a changed file is written back, it gets the line-ending style of its first line
  ending (``\\r\\n`` or ``\\n``). New files use ``\\n``. A file with mixed line endings
  is written with that one style throughout, but only if an operation changed it.
"""

import contextlib
import errno
import os
import posixpath
import re
import secrets
import shutil
import stat
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from joinwright._paths import validate_path
from joinwright.errors import InvalidPathError, WorkspaceError, WriteError

__all__ = ["FileChange", "Workspace", "normalize_newlines"]

_TEMP_SUFFIX = ".joinwright-tmp"


@dataclass(frozen=True)
class FileChange:
    """One file's content before and after a plan.

    Args:
        path: The file, relative to the project root.
        before: The content on disk before the plan, or ``None`` if the file didn't exist.
        after: The content after the plan, or ``None`` if the plan deletes the file.
        newline: The line ending the file has on disk and is written with, ``"\\n"`` or
            ``"\\r\\n"``. ``before`` and ``after`` always use ``"\\n"``; diffs use this.
    """

    path: str
    before: str | None
    after: str | None
    newline: str = "\n"

    @property
    def kind(self) -> Literal["create", "modify", "delete"]:
        """Whether the plan creates, modifies or deletes the file."""
        if self.before is None:
            return "create"
        if self.after is None:
            return "delete"
        return "modify"


@dataclass
class _Entry:
    target: Path
    original: str | None
    current: str | None
    newline: str
    raw: bytes | None  # what was read, to notice a change since then (ADR-0036)


_LINE_ENDING = re.compile(r"\r+\n")


def normalize_newlines(text: str) -> str:
    """Return ``text`` with every line ending as ``\\n``.

    Any run of ``\\r`` characters directly before a ``\\n`` counts as part of the line
    ending, so the result never contains ``\\r\\n`` and normalizing twice changes nothing.
    A ``\\r`` that isn't followed by ``\\n`` is kept.
    """
    return _LINE_ENDING.sub("\n", text)


def _detect_newline(text: str) -> str:
    index = text.find("\n")
    return "\r\n" if index > 0 and text[index - 1] == "\r" else "\n"


class Workspace:
    """An in-memory, change-tracking view of the files in a project directory.

    Args:
        root: The project directory. It must exist.

    Raises:
        WorkspaceError: if ``root`` is not an existing directory.
    """

    def __init__(self, root: str | os.PathLike[str]) -> None:
        root_path = Path(root)
        if not root_path.is_dir():
            raise WorkspaceError(f"project directory {str(root_path)!r} does not exist")
        self._root = root_path.resolve()
        # Keyed by real path (symlinks resolved, relative to the root), so two plan paths
        # that name the same file share one entry.
        self._files: dict[str, _Entry] = {}
        self._real_paths: dict[str, str] = {}

    @property
    def root(self) -> Path:
        """The resolved project directory."""
        return self._root

    def read(self, path: str) -> str | None:
        """Return the current text of ``path``, or ``None`` if it doesn't exist.

        Line endings in the returned text are always ``\\n``.

        Raises:
            InvalidPathError: if the path is invalid or resolves outside the project.
            WorkspaceError: if the path is a directory, can't be read, or isn't UTF-8.
        """
        return self._entry(path).current

    def exists(self, path: str) -> bool:
        """Return whether ``path`` exists in the workspace (on disk or created by a plan)."""
        return self.read(path) is not None

    def has_file(self, path: str) -> bool:
        """Return whether ``path`` is a file, without reading it.

        Unlike :meth:`exists`, this works for a file that isn't UTF-8 text.

        Raises:
            InvalidPathError: if the path is invalid or resolves outside the project.
        """
        real = self.real_path(path)
        entry = self._files.get(real)
        return (self._root / real).is_file() if entry is None else entry.current is not None

    def write(self, path: str, text: str) -> None:
        """Set the content of ``path`` in memory. Nothing is written to disk.

        Raises:
            InvalidPathError: if the path is invalid or resolves outside the project.
            WorkspaceError: if the path is a directory, or a parent of it is a file.
        """
        real = self.real_path(path)
        entry = self._entry(real)
        self._check_parents(real)
        entry.current = normalize_newlines(text)

    def delete(self, path: str) -> None:
        """Remove ``path`` in memory. Nothing on disk changes until :meth:`commit`.

        Raises:
            InvalidPathError: if the path is invalid or resolves outside the project.
            WorkspaceError: if the path is a directory, can't be read, or isn't UTF-8.
        """
        self._entry(path).current = None

    def real_path(self, path: str) -> str:
        """Return the project-relative path of the file ``path`` really refers to.

        Symlinks are resolved, so a link and its target give the same result. Reads and
        writes through either path see the same content.

        Raises:
            InvalidPathError: if the path is invalid, too long for the file system, or
                resolves outside the project.
        """
        normalized = validate_path(path)
        real = self._real_paths.get(normalized)
        if real is None:
            # Resolve symlinks, so a link can't be used to reach outside the project.
            target = (self._root / normalized).resolve()
            if not target.is_relative_to(self._root):
                raise InvalidPathError(
                    f"path {normalized!r} resolves to {str(target)!r}, outside the project"
                    " (through a symbolic link)"
                )
            real = target.relative_to(self._root).as_posix()
            self._check_length(real)
            self._real_paths[normalized] = real
        return real

    def changes(self) -> list[FileChange]:
        """Return the files whose content differs from disk, sorted by path.

        Each change names the file's real path (see :meth:`real_path`).
        """
        return [
            FileChange(path, entry.original, entry.current, entry.newline)
            for path, entry in sorted(self._files.items())
            if entry.current != entry.original
        ]

    def created(self) -> list[str]:
        """Return the files that are only in memory so far, sorted by path."""
        return [change.path for change in self.changes() if change.before is None]

    def original(self, path: str) -> str | None:
        """Return the text of ``path`` on disk, without the changes made here."""
        return self._entry(path).original

    def snapshot(self) -> dict[str, str | None]:
        """Return the current text of every file read or written so far, for :meth:`restore`."""
        return {path: entry.current for path, entry in self._files.items()}

    def restore(self, snapshot: Mapping[str, str | None]) -> None:
        """Undo every change made in memory since ``snapshot`` was taken."""
        for path, entry in self._files.items():
            entry.current = snapshot.get(path, entry.original)

    def commit(self) -> None:
        """Write all changed files to disk.

        Every changed file is first written to a temporary file next to it, then the
        temporary files are renamed over the targets. If writing any temporary file fails,
        nothing in the project is changed. Existing files keep their permissions; new files
        get the default permissions for the current umask.

        Files to delete go after that, and before the renames, so that the manifest still has
        them if one can't be deleted. A folder that becomes empty by it goes too, also if
        there's only a ``__pycache__`` left in it.

        Right before anything is replaced or deleted, those files are compared with what was
        read. If one has changed since, or appeared or gone, nothing is written.

        Raises:
            WriteError: if writing or deleting fails, or a file changed since it was read.
        """
        changes = self.changes()
        staged: list[tuple[Path, Path]] = []
        created_dirs: list[Path] = []
        deleted: list[Path] = []

        def undo() -> None:
            _discard(temp for temp, _ in staged)
            for directory in reversed(created_dirs):
                with contextlib.suppress(OSError):
                    directory.rmdir()

        try:
            for change in changes:
                entry = self._files[change.path]
                data = _encode(entry)
                if data is None:
                    deleted.append(entry.target)
                    continue
                created_dirs += _make_parents(entry.target.parent)
                staged.append((_write_temp(entry.target, data), entry.target))
        except OSError as exc:
            undo()
            raise WriteError(
                f"could not write {change.path!r}: {exc}. No project files were changed."
            ) from exc
        # Only now, to leave as little time as possible until the files are replaced.
        if changed := [c.path for c in changes if _changed_on_disk(self._files[c.path])]:
            undo()
            raise WriteError(
                f"{' and '.join(changed)} changed while joinwright was running.",
                hint="Nothing was written. Run it again.",
            )
        for done, target in enumerate(deleted):
            try:
                target.unlink(missing_ok=True)
            except OSError as exc:
                _discard(temp for temp, _ in staged)
                raise WriteError(
                    f"could not delete {str(target)!r}: {exc}. {done} of {len(deleted)} files"
                    " were deleted before the failure, and nothing else was changed."
                ) from exc
        for done, (temp, target) in enumerate(staged):
            try:
                os.replace(temp, target)
            except OSError as exc:
                _discard(temp for temp, _ in staged[done:])
                raise WriteError(
                    f"could not replace {str(target)!r}: {exc}. {done} of {len(staged)}"
                    " changed files were written before the failure."
                ) from exc
        for change in changes:
            entry = self._files[change.path]
            entry.original = entry.current
            entry.raw = _encode(entry)
        for target in deleted:
            self._remove_empty(target.parent)

    def _remove_empty(self, directory: Path) -> None:
        """Remove ``directory`` and the ones above it, as long as they have nothing in them.

        Python can import a folder without files, and one with only ``__pycache__``.
        """
        with contextlib.suppress(OSError):
            while directory != self._root:
                left = list(directory.iterdir())
                if [path.name for path in left] == ["__pycache__"] and not left[0].is_symlink():
                    shutil.rmtree(left[0])
                directory.rmdir()  # fails if there's anything in it
                directory = directory.parent

    def _entry(self, path: str) -> _Entry:
        real = self.real_path(path)
        entry = self._files.get(real)
        if entry is None:
            entry = self._load(real)
            self._files[real] = entry
        return entry

    def _load(self, path: str) -> _Entry:
        # ``path`` is already a real path, so writing to the target keeps any link in place.
        target = self._root / path
        if target.is_dir():
            raise WorkspaceError(f"{path!r} is a directory, not a file")
        if not target.exists():
            return _Entry(target, None, None, "\n", None)
        try:
            raw = target.read_bytes()
        except OSError as exc:
            raise WorkspaceError(f"could not read {path!r}: {exc}") from exc
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WorkspaceError(
                f"{path!r} is not valid UTF-8 ({exc.reason} at byte {exc.start});"
                " joinwright only edits UTF-8 text files"
            ) from exc
        normalized = normalize_newlines(text)
        return _Entry(target, normalized, normalized, _detect_newline(text), raw)

    def _check_length(self, path: str) -> None:
        # Each name on its own too: below a directory that doesn't exist yet, the file system
        # reports that instead.
        for name in (*PurePosixPath(path).parts, path):
            try:
                os.lstat(self._root / name)
            except OSError as exc:
                if exc.errno == errno.ENAMETOOLONG:
                    which = "is" if name == path else f"has a name, {name!r}, that is"
                    raise InvalidPathError(
                        f"path {path!r} {which} too long for this file system",
                        hint="Use a shorter name.",
                    ) from exc

    def _check_parents(self, path: str) -> None:
        parent = posixpath.dirname(path)
        while parent:
            entry = self._files.get(parent)
            is_file = entry.current is not None if entry else (self._root / parent).is_file()
            if is_file:
                raise WorkspaceError(f"can't create {path!r}: its parent {parent!r} is a file")
            parent = posixpath.dirname(parent)
        prefix = path + "/"
        for other, entry in self._files.items():
            if other.startswith(prefix) and entry.current is not None:
                raise WorkspaceError(
                    f"can't create {path!r}: the plan already creates {other!r} inside it"
                )


def _encode(entry: _Entry) -> bytes | None:
    """What the file has on disk once ``entry`` is written, or ``None`` if it's deleted."""
    return None if entry.current is None else entry.current.replace("\n", entry.newline).encode()


def _changed_on_disk(entry: _Entry) -> bool:
    try:
        now = entry.target.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        now = None
    except OSError:  # it could be read before, or wasn't there: now it's e.g. a directory
        return True
    return now != entry.raw


def _make_parents(directory: Path) -> list[Path]:
    """Create ``directory`` and missing parents; return the ones created, outermost first."""
    missing: list[Path] = []
    while not directory.exists():
        missing.append(directory)
        directory = directory.parent
    created: list[Path] = []
    for path in reversed(missing):
        path.mkdir()
        created.append(path)
    return created


def _write_temp(target: Path, data: bytes) -> Path:
    # Only the start of the name, so that a name as long as is allowed still fits.
    temp = target.with_name(f".{target.name[:40]}.{secrets.token_hex(4)}{_TEMP_SUFFIX}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    # 0o666 lets the umask decide a new file's permissions, like any other new file.
    fd = os.open(temp, flags, 0o666)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        if target.exists():
            os.chmod(temp, stat.S_IMODE(target.stat().st_mode))
    except OSError:
        _discard([temp])
        raise
    return temp


def _discard(paths: Iterable[Path]) -> None:
    for path in paths:
        with contextlib.suppress(OSError):
            path.unlink()
