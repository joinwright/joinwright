"""joinwright: a library and CLI for writing code generators.

A generator builds a :class:`Plan` of operations (see :mod:`joinwright.ops`).
:func:`execute` applies the plan to a project in memory, returns a diff, and, unless it is
a dry run, writes the changed files.
"""

from importlib.metadata import version

from joinwright import ops
from joinwright.engine import Result, execute
from joinwright.errors import JoinwrightError
from joinwright.plan import Operation, Plan
from joinwright.render import Templates
from joinwright.workspace import FileChange

__version__: str = version("joinwright")
"""The installed version of joinwright, read from the package metadata."""

__all__ = [
    "FileChange",
    "JoinwrightError",
    "Operation",
    "Plan",
    "Result",
    "Templates",
    "__version__",
    "execute",
    "ops",
]
