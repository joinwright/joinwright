"""ReplaceRegion and the region backend: marked regions in any text file."""

from typing import Any

import pytest

from joinwright import ops
from joinwright.backends._base import BackendRegistry, default_registry
from joinwright.backends._python_cst import PythonBackend
from joinwright.backends._region import RegionBackend, comment_for
from joinwright.errors import ConflictError, PlanError, UnsupportedOperationError
from joinwright.ops._region import marker

backend = RegionBackend()

REGION = "# BEGIN joinwright:routes\nx = 1\n# END joinwright:routes\n"


def region(path: str = "app.py", content: Any = "x = 1\n", **kwargs: Any) -> ops.ReplaceRegion:
    return ops.ReplaceRegion(path, kwargs.pop("region_id", "routes"), content, **kwargs)


def apply(source: str, op: ops.ReplaceRegion) -> str:
    """Apply ``op``, and check applying it again changes nothing."""
    result = backend.apply(source, op)
    assert backend.apply(result, op) == result, "ReplaceRegion isn't idempotent"
    return result


# The op


def test_the_content_gets_a_final_newline() -> None:
    assert region(content="x = 1").content == "x = 1\n"
    assert region(content="a\r\nb").content == "a\nb\n"
    assert region(content="").content == ""


@pytest.mark.parametrize("region_id", ["", "-x", "a b", "a!", 1])
def test_a_region_id_is_a_simple_name(region_id: Any) -> None:
    with pytest.raises(PlanError, match=r"^ReplaceRegion 'app.py': region_id must be "):
        region(region_id=region_id)


def test_ids_can_have_paths_and_dots() -> None:
    assert region(region_id="api/v1.routes:main").region_id == "api/v1.routes:main"


def test_content_must_be_text_without_markers() -> None:
    with pytest.raises(PlanError, match=r"content must be a str, not 1$"):
        region(content=1)
    with pytest.raises(PlanError, match=r"contains a region marker .*; regions can't nest$"):
        region(content="# BEGIN joinwright:other\n")


def test_position_and_comment_are_checked() -> None:
    with pytest.raises(PlanError, match=r"position must be 'start' or 'end', not 'after'$"):
        region(position="after")
    assert region(comment=["<!--", "-->"]).comment == ("<!--", "-->")
    for comment in ["", " #", "a\nb", ("/*",), ("/*", ""), 1]:
        with pytest.raises(PlanError, match=r"comment must be a line comment's prefix"):
            region(comment=comment)


def test_markers() -> None:
    assert marker("#", False, "a") == "# BEGIN joinwright:a"
    assert marker(("<!--", "-->"), True, "a") == "<!-- END joinwright:a -->"


# Adding a region


def test_a_new_region_goes_at_the_end_set_apart() -> None:
    assert apply("import os\n", region()) == "import os\n\n" + REGION
    assert apply("import os", region()) == "import os\n\n" + REGION
    assert apply("import os\n\n", region()) == "import os\n\n" + REGION
    assert apply("", region()) == REGION
    assert apply("\n", region()) == "\n" + REGION


def test_a_new_region_at_the_start() -> None:
    op = region(position="start")
    assert apply("import os\n", op) == REGION + "\nimport os\n"
    assert apply("\nimport os\n", op) == REGION + "\nimport os\n"
    assert apply("", op) == REGION
    assert apply("#!/usr/bin/env python\nimport os\n", op) == (
        "#!/usr/bin/env python\n" + REGION + "\nimport os\n"
    )
    op = region("a.svg", "<!-- x -->", position="start")
    assert apply('<?xml version="1.0"?>\n<svg/>\n', op) == (
        '<?xml version="1.0"?>\n<!-- BEGIN joinwright:routes -->\n<!-- x -->\n'
        "<!-- END joinwright:routes -->\n\n<svg/>\n"
    )


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("main.ts", "//"),
        ("Dockerfile", "#"),
        ("docker/Dockerfile", "#"),
        (".gitignore", "#"),
        ("query.SQL", "--"),
        ("README.md", ("<!--", "-->")),
        ("site.css", ("/*", "*/")),
        ("notes.unknown", None),
        ("LICENSE", None),
    ],
)
def test_comment_syntax_by_file_type(path: str, expected: object) -> None:
    assert comment_for(path) == expected


def test_a_file_type_without_known_comments_needs_comment() -> None:
    with pytest.raises(PlanError) as info:
        backend.apply("a\n", region("notes.unknown"))
    assert str(info.value) == (
        "ReplaceRegion 'notes.unknown': joinwright doesn't know the comment syntax of"
        " '.unknown' files, so it can't add the markers of region 'routes'"
    )
    assert info.value.hint == (
        "Pass comment= to ReplaceRegion, e.g. comment='#', or add the markers to"
        " notes.unknown by hand."
    )
    with pytest.raises(PlanError, match=r"syntax of 'LICENSE' files"):
        backend.apply("a\n", region("LICENSE"))
    result = apply("a\n", region("notes.unknown", comment=";"))
    assert result == "a\n\n; BEGIN joinwright:routes\nx = 1\n; END joinwright:routes\n"
    marked = "a\n# BEGIN joinwright:routes\n# END joinwright:routes\n"  # markers are enough
    assert apply(marked, region("LICENSE")) == marked.replace("# END", "x = 1\n# END")


def test_json_files_cant_have_regions() -> None:
    for op in (region("a.json"), region("a.json", comment="//")):
        with pytest.raises(PlanError) as info:
            backend.apply("{}\n", op)
        assert str(info.value) == (
            "ReplaceRegion 'a.json': JSON has no comments, so a JSON file can't have marked regions"
        )
        assert info.value.hint == "Edit it with SetKey or AppendToArray."


# A region that's there


def test_the_same_content_changes_nothing() -> None:
    source = "a\n" + REGION + "b\n"
    assert backend.apply(source, region()) == source


def test_an_empty_region_is_filled() -> None:
    source = "a\n# BEGIN joinwright:routes\n\n# END joinwright:routes\nb\n"
    assert apply(source, region()) == "a\n" + REGION + "b\n"
    assert apply("# BEGIN joinwright:routes\n# END joinwright:routes", region()) == REGION[:-1]


def test_other_content_is_a_conflict_unless_replace() -> None:
    source = "a\n" + REGION.replace("x = 1", "y = 2\nz = 3")
    with pytest.raises(ConflictError) as info:
        backend.apply(source, region())
    assert str(info.value) == (
        "ReplaceRegion 'app.py': region 'routes' (lines 2 to 5) has other content, and"
        " joinwright won't replace content it didn't write"
    )
    assert info.value.hint == (
        "Empty region 'routes' in app.py, or change its content to the generator's, and run again."
    )
    assert apply(source, region(replace=True)) == "a\n" + REGION
    assert apply(source, region(content="", replace=True)) == (
        "a\n# BEGIN joinwright:routes\n# END joinwright:routes\n"
    )


def test_the_content_is_indented_as_the_begin_marker() -> None:
    source = "class A:\n    # BEGIN joinwright:m\n    # END joinwright:m\n    def b(self): ...\n"
    op = region(region_id="m", content="def a(self):\n\n    return 1\n")
    result = apply(source, op)
    assert result == (
        "class A:\n    # BEGIN joinwright:m\n    def a(self):\n\n        return 1\n"
        "    # END joinwright:m\n    def b(self): ...\n"
    )
    assert backend.apply(result.replace("\n\n", "\n    \n"), op) == result.replace(
        "\n\n", "\n    \n"
    )  # a blank line with spaces is still blank


def test_markers_in_any_comment_style_are_found() -> None:
    source = "a\n-- BEGIN joinwright:routes (generated)\nold\n--END joinwright:routes\n"
    result = apply(source, region("notes.unknown", replace=True))
    assert result == "a\n-- BEGIN joinwright:routes (generated)\nx = 1\n--END joinwright:routes\n"


def test_other_regions_and_longer_ids_are_left_alone() -> None:
    source = "# BEGIN joinwright:routes2\n# END joinwright:routes2\n# BEGIN joinwright:routes.v1\n"
    assert apply(source, region()) == source + "\n" + REGION


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "# BEGIN joinwright:routes\nx\n",
            "has a BEGIN marker on line 1 but no END marker after it",
        ),
        (
            "# END joinwright:routes\n# BEGIN joinwright:routes\n",
            "has a BEGIN marker on line 2 but no END marker after it",
        ),
        (
            "x\n# END joinwright:routes\n",
            "has an END marker on line 2 but no BEGIN marker before it",
        ),
        (
            REGION + REGION,
            "is marked more than once (lines 1, 3, 4, 6), so joinwright can't tell which to change",
        ),
    ],
)
def test_broken_markers_are_a_conflict(source: str, message: str) -> None:
    with pytest.raises(ConflictError) as info:
        backend.apply(source, region())
    assert str(info.value) == f"ReplaceRegion 'app.py': region 'routes' {message}"
    assert info.value.hint == "Fix the markers of region 'routes' in app.py and run again."


def test_the_backend() -> None:
    assert backend.supports(region())
    assert not backend.supports(ops.AddImport("a.py", "os"))
    assert backend.identity(region()) == "region 'routes'"
    assert backend.identity(ops.AddImport("a.py", "os")) is None
    backend.validate("anything (", "a.py")


# The registry


def test_regions_work_in_any_file() -> None:
    registry = default_registry()
    for path in ("app.py", "pyproject.toml", "Dockerfile", "notes.unknown"):
        assert registry.backend_for(region(path)).name == "region"
    assert [b.name for b in registry.backends_for("app.py")] == ["python", "region"]
    assert [b.name for b in registry.backends_for("Dockerfile")] == ["region"]


def test_backends_for_every_file_arent_listed_as_tried() -> None:
    registry = BackendRegistry([PythonBackend(), RegionBackend()], entry_points=False)
    with pytest.raises(UnsupportedOperationError) as info:
        registry.backend_for(ops.SetKey("a.txt", "a", 1))
    assert str(info.value) == (
        "SetKey 'a.txt': no edit backend handles .txt files (backends handle: .py, .pyi)"
    )
