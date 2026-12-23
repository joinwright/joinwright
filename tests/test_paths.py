import posixpath
from pathlib import PurePosixPath

import pytest
from hypothesis import given
from hypothesis import strategies as st

from joinwright._paths import validate_path
from joinwright.errors import InvalidPathError


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("README.md", "README.md"),
        ("app/main.py", "app/main.py"),
        ("./app/main.py", "app/main.py"),
        ("app//main.py", "app/main.py"),
        ("app/../setup.cfg", "setup.cfg"),
        ("a/b/../../c", "c"),
        (".joinwright/manifest.toml", ".joinwright/manifest.toml"),
        ("~/notes.txt", "~/notes.txt"),  # a directory literally named "~"
    ],
)
def test_valid_paths_are_normalized(path: str, expected: str) -> None:
    assert validate_path(path) == expected


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("", "must not be empty"),
        ("a\0b", "NUL"),
        ("app\\main.py", "forward slashes"),
        ("/etc/passwd", "absolute"),
        ("C:/x.py", "absolute"),
        ("c:x.py", "absolute"),
        ("app/", "must name a file"),
        (".", "project root"),
        ("a/..", "project root"),
        ("..", "escapes"),
        ("../x.py", "escapes"),
        ("a/../../x.py", "escapes"),
    ],
)
def test_invalid_paths_are_rejected(path: str, message: str) -> None:
    with pytest.raises(InvalidPathError, match=message):
        validate_path(path)


@pytest.mark.parametrize("path", [None, 1, b"a.py"])
def test_non_string_paths_are_rejected(path: object) -> None:
    with pytest.raises(InvalidPathError, match=r"must be a string"):
        validate_path(path)


def test_invalid_path_error_is_a_value_error() -> None:
    with pytest.raises(ValueError):
        validate_path("")


_segment = st.sampled_from(["a", "b", "..", ".", "", "c.py"])


@given(st.lists(_segment, min_size=1, max_size=8).map("/".join))
def test_validated_paths_stay_inside_the_project(path: str) -> None:
    try:
        result = validate_path(path)
    except InvalidPathError:
        return
    assert not result.startswith(("/", "../"))
    assert result not in {".", ".."}
    assert posixpath.normpath(result) == result
    assert validate_path(result) == result


def test_a_path_object_says_how_to_make_it_a_string() -> None:
    with pytest.raises(InvalidPathError, match=r"must be a string") as exc_info:
        validate_path(PurePosixPath("a.py"))
    assert exc_info.value.hint == "Pass path.as_posix()."
