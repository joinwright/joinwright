"""Built-in example generators shipped with joinwright.

Each built-in generator lives in its own module in this package, with its templates in
``templates/`` next to it, and is listed in :data:`GENERATORS`.
"""

from typing import Any

from joinwright._builtins.license import license_file
from joinwright._generators import Generator

__all__ = ["GENERATORS"]

GENERATORS: list[Generator[Any]] = [license_file]
"""The built-in generators, found by discovery before installed and project-local ones."""
