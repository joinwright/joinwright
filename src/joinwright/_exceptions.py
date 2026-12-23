"""Describing exceptions raised by other people's code: generators, templates, packages."""

__all__ = ["describe_exception"]


def describe_exception(exc: BaseException) -> str:
    """``exc`` as Python shows it at the end of a traceback: ``KeyError: 'version'``."""
    message = str(exc)
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__
