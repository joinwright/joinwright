"""joinwright: a library and CLI for writing code generators.

A generator, defined with :func:`generator`, builds a :class:`Plan` of operations (see
:mod:`joinwright.ops`). :func:`run` finds a generator by name and runs it; :func:`execute`
applies any plan to a project in memory, returns a diff, and, unless it is a dry run,
writes the changed files.
"""

from importlib.metadata import version

from joinwright import anchors, ops
from joinwright.engine import Kept, Result, Skipped, execute
from joinwright.errors import JoinwrightError
from joinwright.generators import Context, Generator, NoOptions, generator
from joinwright.plan import Operation, Plan
from joinwright.render import Templates
from joinwright.runner import run
from joinwright.workspace import FileChange

__version__: str = version("joinwright")
"""The installed version of joinwright, read from the package metadata."""

__all__ = [
    "Context",
    "FileChange",
    "Generator",
    "JoinwrightError",
    "Kept",
    "NoOptions",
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
