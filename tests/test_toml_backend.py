"""The TOML edit backend (tomlkit): SetKey and AppendToArray on .toml files."""

import re
import textwrap
import tomllib
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from joinwright import ops
from joinwright.backends._base import default_registry
from joinwright.backends._config_toml import TomlBackend
from joinwright.errors import (
    BackendError,
    ConflictError,
    NotApplicableError,
    ParseError,
    UnsupportedOperationError,
)

backend = TomlBackend()

PYPROJECT = """\
# The project.
[project]
name = "app"  # the name
dependencies = [
    "click>=8",  # the CLI
    "jinja2",
]

[project.urls]
Homepage = "https://example.com"

[tool.ruff]
line-length = 88
"""


def _apply(source: str, op: ops.SetKey | ops.AppendToArray | ops.AddDependency) -> str:
    """Apply ``op``, check the result parses, and that applying it again changes nothing."""
    result = backend.apply(textwrap.dedent(source), op)
    backend.validate(result, op.path)
    assert backend.apply(result, op) == result, f"{type(op).__name__} isn't idempotent"
    return result


def _set(key: Any, value: Any, **kwargs: Any) -> ops.SetKey:
    return ops.SetKey("pyproject.toml", key, value, **kwargs)


def _append(key: Any, value: Any) -> ops.AppendToArray:
    return ops.AppendToArray("pyproject.toml", key, value)


def test_it_is_a_built_in_backend_for_toml_files() -> None:
    assert default_registry().backend_for(_set("a", 1)).name == "toml"
    assert backend.supports(_append("a", 1))
    assert not backend.supports(ops.CreateFile("a.toml", ""))
    assert backend.identity(_set("tool.ruff.line-length", 1)) == "key 'tool.ruff.line-length'"
    assert backend.identity(_append("a", 1)) is None


def test_validate_reports_the_line_and_column() -> None:
    message = r"^'a.toml' isn't valid TOML: .*\(at line 2, column 5\)$"
    with pytest.raises(ParseError, match=message) as info:
        backend.validate("a = 1\nb = \n", "a.toml")
    assert info.value.hint == "Fix the syntax error in a.toml and run again."


# --- SetKey ----------------------------------------------------------------------------


def test_set_adds_a_key_and_keeps_everything_else() -> None:
    result = _apply(PYPROJECT, _set("project.version", "0.1.0"))
    assert result == PYPROJECT.replace(
        '    "jinja2",\n]\n', '    "jinja2",\n]\nversion = "0.1.0"\n'
    )


def test_set_adds_a_missing_section_without_empty_headings() -> None:
    result = _apply(PYPROJECT, _set("tool.uv.package", True))
    assert result == PYPROJECT + "\n[tool.uv]\npackage = true\n"
    result = _apply("a = 1\n", _set("tool.ruff.lint.select", ["E", "F"]))
    assert result == 'a = 1\n\n[tool.ruff.lint]\nselect = ["E", "F"]\n'


def test_set_puts_a_top_level_key_before_the_tables() -> None:
    assert _apply(PYPROJECT, _set("requires", 1)).startswith("# The project.\nrequires = 1\n")


def test_set_puts_a_new_section_after_its_siblings_out_of_order() -> None:
    source = "[tool.a]\nx = 1\n\n[other]\ny = 2\n\n[tool.b]\nz = 3\n"
    assert _apply(source, _set("tool.c.q", 1)) == (
        "[tool.a]\nx = 1\n\n[tool.c]\nq = 1\n\n[other]\ny = 2\n\n[tool.b]\nz = 3\n"
    )
    assert _apply(source, _set("tool.a.w", 1)).startswith("[tool.a]\nx = 1\nw = 1\n")


def test_set_inside_dotted_keys_and_inline_tables_stays_inline() -> None:
    source = "tool.ruff.line-length = 88\nz = 2\n"
    assert _apply(source, _set("tool.ruff.lint.select", ["E"])) == (
        'tool.ruff.line-length = 88\ntool.ruff.lint = {select = ["E"]}\nz = 2\n'
    )
    assert _apply(source, _set("tool.ruff.fix", True)) == (
        "tool.ruff.line-length = 88\ntool.ruff.fix = true\nz = 2\n"
    )
    source = "[tool.uv]\nsources = { a = { workspace = true } }\n"
    assert _apply(source, _set("tool.uv.sources.b.c", 1)) == (
        "[tool.uv]\nsources = { a = { workspace = true }, b = {c = 1}}\n"
    )


def test_set_deep_inside_an_inline_table() -> None:
    assert _apply("a = { b = { c = 1 } }\n", _set("a.b.d.e", 2)) == (
        "a = { b = { c = 1, d = {e = 2}} }\n"
    )


def test_blank_lines_at_the_end_are_kept() -> None:
    assert _apply("a = 1\n\n", _set("b", 2)) == "a = 1\nb = 2\n\n"


def test_set_writes_dicts_as_inline_tables() -> None:
    op = _set(("tool", "uv", "sources", "app"), {"workspace": True, "extra": {"a": [1, 2.5]}})
    assert _apply("", op) == (
        "[tool.uv.sources]\napp = {workspace = true, extra = {a = [1, 2.5]}}\n"
    )


def test_set_with_the_same_value_changes_nothing() -> None:
    for op in (_set("project.name", "app"), _set("project.dependencies", ["click>=8", "jinja2"])):
        assert backend.apply(PYPROJECT, op) is PYPROJECT


def test_set_with_a_different_value_is_a_conflict() -> None:
    message = (
        r"^SetKey 'pyproject.toml': tool.ruff.line-length is already 88, not 100, and"
        r" joinwright won't replace a value it didn't set\.$"
    )
    with pytest.raises(ConflictError, match=message) as info:
        backend.apply(PYPROJECT, _set("tool.ruff.line-length", 100))
    assert info.value.hint == (
        "Change or remove tool.ruff.line-length in pyproject.toml and run again."
    )
    with pytest.raises(ConflictError, match=r"is already true, not 1,"):
        backend.apply("a = true\n", _set("a", 1))


def test_set_with_replace_replaces_the_value_and_keeps_its_comment() -> None:
    result = _apply(PYPROJECT, _set("project.name", "api", replace=True))
    assert result == PYPROJECT.replace('name = "app"', 'name = "api"')


def test_set_with_replace_keeps_literal_strings_literal() -> None:
    assert _apply("a = 'x'\n", _set("a", "y", replace=True)) == "a = 'y'\n"
    assert _apply("a = 'x'\n", _set("a", "it's", replace=True)) == 'a = "it\'s"\n'
    assert _apply('a = "x"\n', _set("a", "y", replace=True)) == 'a = "y"\n'
    assert _apply("a = 1\n", _set("a", "y", replace=True)) == 'a = "y"\n'


def test_a_section_replaced_by_a_value_keeps_the_blank_line_after_it() -> None:
    source = "[tool.x]\na = 1\n\n[other]\nb = 2\n"
    assert _apply(source, _set("tool.x", {"a": 2}, replace=True)) == (
        "[tool]\nx = {a = 2}\n\n[other]\nb = 2\n"
    )
    source = "[tool]\nz = 1\n\n[tool.x]\na = 1\n\n[other]\nb = 2\n"
    assert _apply(source, _set("tool.x", {"a": 2}, replace=True)) == (
        "[tool]\nz = 1\nx = {a = 2}\n\n[other]\nb = 2\n"
    )
    assert _apply("[x]\na = 1\n", _set("x", 1, replace=True)) == "x = 1\n"


@pytest.mark.parametrize(
    ("key", "what"),
    [
        ("project.name.first", "project.name is a string, not a table, so project.name.first"),
        ("project.dependencies.x", "project.dependencies is an array, not a table"),
        ("tool.ruff.line-length.x.y", "tool.ruff.line-length is a number, not a table"),
    ],
)
def test_a_value_on_the_way_that_isnt_a_table_is_a_conflict(key: str, what: str) -> None:
    with pytest.raises(ConflictError, match=f"^SetKey 'pyproject.toml': {what}") as info:
        backend.apply(PYPROJECT, _set(key, 1, replace=True))
    assert str(info.value).endswith("can't be set")
    assert info.value.hint is not None
    assert info.value.hint.endswith("in pyproject.toml and run again.")


def test_kinds_of_value_in_messages() -> None:
    source = "a = 1979-05-27\nb = false\nc = 1.5\n[[d]]\nx = 1\n"
    for key, kind in [("a", "a date"), ("b", "a boolean"), ("c", "a number"), ("d", "an array")]:
        with pytest.raises(ConflictError, match=f"{key} is {kind}, not a table"):
            backend.apply(source, _set(f"{key}.x", 1))


# --- AppendToArray ---------------------------------------------------------------------


def test_append_keeps_one_element_per_line_and_comments() -> None:
    result = _apply(PYPROJECT, _append("project.dependencies", "fastapi>=0.115"))
    assert result == PYPROJECT.replace('    "jinja2",\n', '    "jinja2",\n    "fastapi>=0.115",\n')


def test_append_keeps_one_line() -> None:
    assert _apply('a = ["x", "y"]\n', _append("a", "z")) == 'a = ["x", "y", "z"]\n'
    assert _apply("a = []\n", _append("a", {"b": 1})) == "a = [{b = 1}]\n"
    source = "a = [\n  1,\n  2\n]\n"
    assert _apply(source, _append("a", 3)) == "a = [\n  1,\n  2,\n  3\n]\n"


def test_append_to_an_empty_array_on_several_lines() -> None:
    assert _apply("a = [\n]\n", _append("a", "c")) == 'a = [\n    "c",\n]\n'
    assert _apply("a = []\n", _append("a", "c")) == 'a = ["c"]\n'


def test_append_follows_the_quotes_of_the_strings_there() -> None:
    assert _apply("a = ['x', 'y']\n", _append("a", "z")) == "a = ['x', 'y', 'z']\n"
    assert _apply("a = ['x', \"y\"]\n", _append("a", "z")) == 'a = [\'x\', "y", "z"]\n'
    assert _apply("a = ['x']\n", _append("a", "it's")) == "a = ['x', \"it's\"]\n"
    assert _apply("a = ['x']\n", _append("a", "a\tb")) == "a = ['x', \"a\\tb\"]\n"
    assert _apply("a = [1]\n", _append("a", "z")) == 'a = [1, "z"]\n'


def test_append_creates_a_missing_array() -> None:
    result = _apply(PYPROJECT, _append("project.optional-dependencies.dev", "pytest"))
    assert result == PYPROJECT.replace(
        "\n[tool.ruff]", '\n[project.optional-dependencies]\ndev = ["pytest"]\n\n[tool.ruff]'
    )


def test_append_of_a_value_already_there_changes_nothing() -> None:
    assert backend.apply(PYPROJECT, _append("project.dependencies", "jinja2")) is PYPROJECT
    assert backend.apply("a = [1, [2, 3]]\n", _append("a", (2, 3))) == "a = [1, [2, 3]]\n"
    assert _apply("a = [1]\n", _append("a", True)) == "a = [1, true]\n"


def test_append_to_something_that_isnt_an_array_is_a_conflict() -> None:
    message = (
        r"^AppendToArray 'pyproject.toml': project.name is a string, not an array, so"
        r' "x" can\'t be appended to it$'
    )
    with pytest.raises(ConflictError, match=message):
        backend.apply(PYPROJECT, _append("project.name", "x"))
    with pytest.raises(ConflictError, match=re.escape("project.urls is a table, not an array")):
        backend.apply(PYPROJECT, _append("project.urls", "x"))
    with pytest.raises(ConflictError, match=re.escape("project.name is a string, not a table, so")):
        backend.apply(PYPROJECT, _append("project.name.x", "x"))


def test_append_to_an_array_of_tables_is_a_conflict() -> None:
    message = (
        r"^AppendToArray 'pyproject.toml': servers is an array of tables \(\[\[servers\]\]\),"
        r" and joinwright doesn't append to those, so {\"a\": 1} can't be appended to it$"
    )
    with pytest.raises(ConflictError, match=message) as info:
        backend.apply("[[servers]]\na = 2\n", _append("servers", {"a": 1}))
    assert info.value.hint == "Add the table to pyproject.toml by hand."


# --- the check on the result -----------------------------------------------------------


def test_an_edit_that_would_change_other_values_is_refused() -> None:
    class Broken(TomlBackend):
        def dump(self, document: Any, source: str) -> str:
            return super().dump(document, source) + "extra = 1\n"

    message = (
        r"^SetKey 'pyproject.toml': the toml edit backend would change more than a\.b, so"
        r" nothing was changed\. This is a bug in joinwright; please report it, with the file\.$"
    )
    with pytest.raises(BackendError, match=message) as info:
        Broken().apply("", _set("a.b", 1))
    assert info.value.hint == "Make the change to pyproject.toml by hand."


_keys = st.text(st.sampled_from("ab-_.é "), min_size=1, max_size=3)
_scalars = st.one_of(
    st.booleans(), st.integers(), st.floats(allow_nan=False, allow_infinity=False), st.text()
)
_values = st.recursive(
    _scalars,
    lambda children: st.lists(children, max_size=3) | st.dictionaries(_keys, children, max_size=3),
    max_leaves=6,
)


@settings(max_examples=60)
@given(key=st.lists(_keys, min_size=1, max_size=3), value=_values)
def test_set_writes_any_value_under_any_key(key: list[str], value: Any) -> None:
    sources = [PYPROJECT, "tool.x = 1\n", "[a]\nb = { c = 1 }\n"]
    for source in sources:
        try:
            result = backend.apply(source, _set(key, value))
        except ConflictError:
            continue  # a table on the way is a value there; tested above
        data: Any = tomllib.loads(result)
        for part in key:
            data = data[part]
        assert backend.apply(result, _set(key, value)) == result


# --- AddDependency ----------------------------------------------------------------------


def _depend(requirement: str, **kwargs: Any) -> ops.AddDependency:
    return ops.AddDependency("pyproject.toml", requirement, **kwargs)


def test_a_missing_dependency_is_appended() -> None:
    result = _apply(PYPROJECT, _depend("fastapi>=0.115"))
    assert result == PYPROJECT.replace('    "jinja2",\n', '    "jinja2",\n    "fastapi>=0.115",\n')
    # A similar name is another package.
    source = '[project]\ndependencies = ["fastapi-pagination"]\n'
    expected = '[project]\ndependencies = ["fastapi-pagination", "fastapi"]\n'
    assert _apply(source, _depend("fastapi")) == expected


@pytest.mark.parametrize("there", ["fastapi", "FastAPI~=0.100", "fastapi[standard]>=0.115; a"])
def test_any_requirement_for_the_package_is_left_alone(there: str) -> None:
    source = f'[project]\ndependencies = ["click", "{there}"]  # ours\n'
    assert _apply(source, _depend("fastapi>=0.115")) == source


def test_a_dependency_group_is_created_and_included_groups_are_skipped() -> None:
    dev = _depend("pytest>=8", key="dependency-groups.dev")
    assert _apply("", dev) == '[dependency-groups]\ndev = ["pytest>=8"]\n'
    source = '[dependency-groups]\ndev = [{include-group = "test"}]\n'
    assert tomllib.loads(_apply(source, dev)) == {
        "dependency-groups": {"dev": [{"include-group": "test"}, "pytest>=8"]}
    }


def test_dependencies_that_arent_an_array_are_a_conflict() -> None:
    message = r"^AddDependency 'pyproject.toml': tool.poetry.dependencies is a table, not an array"
    with pytest.raises(ConflictError, match=message):
        backend.apply(
            '[tool.poetry.dependencies]\nclick = "*"\n',
            _depend("fastapi", key="tool.poetry.dependencies"),
        )


def test_dependencies_are_only_for_toml_files() -> None:
    assert default_registry().backend_for(_depend("fastapi")).name == "toml"
    message = r"no edit backend supports AddDependency on .json files \(tried: json\)"
    with pytest.raises(UnsupportedOperationError, match=message):
        default_registry().backend_for(ops.AddDependency("package.json", "vitest"))


PROJECT_LISTS = ["project.dependencies", "project.optional-dependencies.api"]


@pytest.mark.parametrize("key", PROJECT_LISTS)
def test_a_dependency_needs_a_project_table(key: str) -> None:
    with pytest.raises(NotApplicableError) as info:
        backend.apply('[tool.poetry]\nname = "app"\n', _depend("FastAPI>=0.115", key=key))
    assert str(info.value) == (
        f"didn't add fastapi to {key} in pyproject.toml: the file has no [project] table. If the"
        ' project doesn\'t depend on fastapi yet, add "FastAPI>=0.115" where it keeps its'
        " dependencies."
    )


@pytest.mark.parametrize("key", PROJECT_LISTS)
def test_a_dynamic_list_isnt_added_to(key: str) -> None:
    name = key.split(".")[1]
    source = f'[project]\nname = "app"\ndynamic = ["version", "{name}"]\n'
    with pytest.raises(NotApplicableError, match=f': project.dynamic lists "{name}", so they'):
        backend.apply(source, _depend("fastapi", key=key))
    # Another list isn't affected, nor is a dependency group.
    other = next(k for k in PROJECT_LISTS if k != key)
    assert '"fastapi"' in _apply(source, _depend("fastapi", key=other))
    assert '"fastapi"' in _apply(source, _depend("fastapi", key="dependency-groups.dev"))


def test_a_malformed_dynamic_is_ignored() -> None:
    source = '[project]\nname = "app"\ndynamic = [["dependencies"]]\n'
    assert '"fastapi"' in _apply(source, _depend("fastapi"))


def test_a_project_that_isnt_a_table_is_a_conflict() -> None:
    with pytest.raises(ConflictError, match=r"project is a string, not a table"):
        backend.apply('project = "x"\n', _depend("fastapi"))
