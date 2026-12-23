"""Validation and normalization of project-relative paths used in plans."""

import posixpath
import re
from pathlib import PurePath

from joinwright.errors import InvalidPathError

_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")


def validate_path(path: object) -> str:
    """Return ``path`` as a normalized, project-relative POSIX path.

    Plans are portable, so paths always use forward slashes. ``..`` segments are allowed as
    long as the normalized path stays inside the project.

    Raises:
        InvalidPathError: if the path is not a string, is empty, absolute, uses backslashes,
            names a directory or the project root, or escapes the project.
    """
    if not isinstance(path, str):
        raise InvalidPathError(
            f"path must be a string, not {type(path).__name__}: {path!r}",
            hint="Pass path.as_posix()." if isinstance(path, PurePath) else None,
        )
    if not path:
        raise InvalidPathError("path must not be empty")
    if "\0" in path:
        raise InvalidPathError(f"path must not contain NUL characters: {path!r}")
    if "\\" in path:
        raise InvalidPathError(
            f"path {path!r} contains a backslash; use forward slashes in plan paths"
        )
    if path.startswith("/") or _WINDOWS_DRIVE.match(path):
        raise InvalidPathError(
            f"path {path!r} is absolute; plan paths are relative to the project root"
        )
    if path.endswith("/"):
        raise InvalidPathError(f"path {path!r} ends with '/'; it must name a file")
    normalized = posixpath.normpath(path)
    if normalized == ".":
        raise InvalidPathError(f"path {path!r} refers to the project root, not a file")
    if normalized == ".." or normalized.startswith("../"):
        raise InvalidPathError(f"path {path!r} escapes the project root")
    return normalized
