"""Command-line entry point for joinwright.

This is a placeholder until the real CLI lands in Phase 2 (see ``docs/plan.md``). It only
reports the version and how to get help.
"""

import argparse
from collections.abc import Sequence

from joinwright import __version__

_DESCRIPTION = "joinwright: write code generators with safe, syntax-aware edits."
_EPILOG = "joinwright is in early development: no generator commands are available yet."


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="joinwright", description=_DESCRIPTION, epilog=_EPILOG)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the joinwright command line.

    Args:
        argv: The arguments to parse, without the program name. Defaults to
            ``sys.argv[1:]``.

    Returns:
        The process exit code.
    """
    parser = _build_parser()
    parser.parse_args(argv)
    print(f"joinwright {__version__}")
    parser.print_usage()
    print(_EPILOG)
    return 0
