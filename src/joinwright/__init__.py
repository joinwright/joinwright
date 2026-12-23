"""joinwright: a library and CLI for writing code generators.

A generator, defined with :func:`generator`, builds a :class:`Plan` of operations (see
:mod:`joinwright.ops`). :func:`run` finds a generator by name and runs it; :func:`execute`
applies any plan to a project in memory, returns a diff, and, unless it is a dry run,
writes the changed files.

The public API is what ``__all__`` lists here and in :mod:`joinwright.ops`,
:mod:`joinwright.anchors`, :mod:`joinwright.errors`, :mod:`joinwright.testing` and
:mod:`joinwright.backends`. Modules whose name starts with ``_`` can change in any release
(ADR-0029).
"""

from importlib.metadata import version as _version

from joinwright import anchors, ops
from joinwright._engine import Kept, OnHandEdit, Result, Skipped, execute
from joinwright._formatting import Formatter
from joinwright._generators import Context, Generator, GeneratorFunction, NoOptions, generator
from joinwright._plan import Operation, Plan
from joinwright._render import Templates
from joinwright._runner import run
from joinwright._workspace import FileChange
from joinwright.errors import JoinwrightError

__version__: str = _version("joinwright")
"""The installed version of joinwright, read from the package metadata."""

__all__ = [
    "Context",
    "FileChange",
    "Formatter",
    "Generator",
    "GeneratorFunction",
    "JoinwrightError",
    "Kept",
    "NoOptions",
    "OnHandEdit",
    "Operation",
    "Plan",
    "Result",
    "Skipped",
    "Templates",
    "__version__",
    "anchors",
    "execute",
    "generator",
    "ops",
    "run",
]
