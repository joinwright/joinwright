from importlib.metadata import version

import joinwright


def test_version_matches_package_metadata() -> None:
    assert joinwright.__version__ == version("joinwright")


def test_version_is_exported() -> None:
    assert "__version__" in joinwright.__all__
