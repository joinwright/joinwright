"""Edit backends: how operations that edit existing files are applied (design §8).

An :class:`EditBackend` implements operations for one kind of file, chosen by the file's
extension. joinwright ships backends for Python, TypeScript, TOML, JSON and YAML files;
installed packages can add more through the ``joinwright.backends`` entry point group. Each
entry point names a backend object, or a class that is called without arguments to make one.

For an operation on ``app/main.py``, the backends that handle ``.py`` files are asked in
order, built-ins first, and the first whose :meth:`~EditBackend.supports` returns true
applies it. Then the backends for every file type (``extensions = ("*",)``) are asked:
the region backend, for :class:`~joinwright.ops.ReplaceRegion` (ADR-0021). Packages can
add backends for new file types, or for new operations on file types joinwright already
handles, but can't replace a built-in backend's operations.
"""

from joinwright.backends._base import EditBackend

__all__ = ["EditBackend"]
