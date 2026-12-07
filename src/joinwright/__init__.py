"""joinwright: a library and CLI for writing code generators."""

from importlib.metadata import version

__version__: str = version("joinwright")
"""The installed version of joinwright, read from the package metadata."""

__all__ = ["__version__"]
