"""The JSON edit backend: SetKey and AppendToArray on .json files, splicing the text."""

import json
import textwrap
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from joinwright import ops
from joinwright.backends._base import default_registry
from joinwright.backends._config_json import JsonBackend
from joinwright.errors import ConflictError, ParseError

backend = JsonBackend()

PACKAGE = """\
{
  "name": "acme",
  "version": "1.0.0",
  "files": ["dist", "src"],
  "scripts": {
    "build": "tsc"
  },
  "keywords": [],
  "dependencies": {},
  "author": "Zo\\u00eb"
}
"""


def _apply(source: str, op: ops.SetKey | ops.AppendToArray) -> str:
    """Apply ``op``, check the result parses, and that applying it again changes nothing."""
    result = backend.apply(textwrap.dedent(source), op)
    backend.validate(result, op.path)
    assert backend.apply(result, op) == result, f"{type(op).__name__} isn't idempotent"
    return result


def _set(key: Any, value: Any, **kwargs: Any) -> ops.SetKey:
    return ops.SetKey("package.json", key, value, **kwargs)


def _append(key: Any, value: Any) -> ops.AppendToArray:
    return ops.AppendToArray("package.json", key, value)


def test_it_is_a_built_in_backend_for_json_files() -> None:
    assert default_registry().backend_for(_set("a", 1)).name == "json"
    assert backend.identity(_set("scripts.test", "x")) == "key 'scripts.test'"


def test_validate_reports_the_line_and_column() -> None:
    with pytest.raises(ParseError) as info:
        backend.validate('{\n  "a": 1,\n}\n', "a.json")
    assert str(info.value) == (
        "'a.json' isn't valid JSON: line 2, column 9: Illegal trailing comma before end of object"
    )
    assert info.value.hint == "Fix the syntax error in a.json and run again."


def test_validate_says_when_a_file_has_comments() -> None:
    with pytest.raises(ParseError) as info:
        backend.validate('{\n  // the compiler\n  "a": 1\n}\n', "tsconfig.json")
    assert info.value.hint == (
        "tsconfig.json looks like it has comments, which JSON doesn't allow; joinwright"
        " doesn't edit JSON with comments (JSONC) yet."
    )


def test_set_adds_a_member_and_keeps_every_other_byte() -> None:
    result = _apply(PACKAGE, _set("scripts.test", "vitest run"))
    assert result == PACKAGE.replace('"tsc"\n', '"tsc",\n    "test": "vitest run"\n')


def test_set_fills_an_empty_object_over_several_lines() -> None:
    result = _apply(PACKAGE, _set("dependencies.react", "^19.0.0"))
    assert result == PACKAGE.replace(
        '"dependencies": {}', '"dependencies": {\n    "react": "^19.0.0"\n  }'
    )


def test_set_writes_new_objects_like_json_stringify() -> None:
    result = _apply(PACKAGE, _set("a.b", {"x": [1, 2], "y": {}, "z": "é"}))
    assert result.endswith(
        '  "author": "Zo\\u00eb",\n'
        '  "a": {\n'
        '    "b": {\n'
        '      "x": [\n'
        "        1,\n"
        "        2\n"
        "      ],\n"
        '      "y": {},\n'
        '      "z": "é"\n'
        "    }\n"
        "  }\n"
        "}\n"
    )


def test_set_replaces_a_value_in_place() -> None:
    result = _apply(PACKAGE, _set("version", "2.0.0", replace=True))
    assert result == PACKAGE.replace('"1.0.0"', '"2.0.0"')
    result = _apply(PACKAGE, _set("scripts", {"dev": "vite"}, replace=True))
    assert result == PACKAGE.replace('"build": "tsc"', '"dev": "vite"')
    result = _apply(PACKAGE, _set("files", "dist", replace=True))
    assert result == PACKAGE.replace('["dist", "src"]', '"dist"')


def test_set_with_a_different_value_is_a_conflict() -> None:
    with pytest.raises(ConflictError, match=r"^SetKey 'package.json': version is already"):
        backend.apply(PACKAGE, _set("version", "2.0.0"))
    with pytest.raises(ConflictError, match=r"name is a string, not an object, so name\.x"):
        backend.apply(PACKAGE, _set("name.x", 1))


def test_the_top_level_must_be_an_object() -> None:
    message = r"^SetKey 'package.json': the file is an array, not an object, so a can't be set$"
    with pytest.raises(ConflictError, match=message):
        backend.apply("[1]\n", _set("a", 1))


def test_append_keeps_an_array_on_one_line() -> None:
    result = _apply(PACKAGE, _append("files", "lib"))
    assert result == PACKAGE.replace('["dist", "src"]', '["dist", "src", "lib"]')


def test_append_to_an_empty_array_goes_over_several_lines() -> None:
    result = _apply(PACKAGE, _append("keywords", "cli"))
    assert result == PACKAGE.replace('"keywords": []', '"keywords": [\n    "cli"\n  ]')


def test_append_to_an_array_over_several_lines() -> None:
    source = '{\n\t"a": [\n\t\t1\n\t]\n}'
    assert _apply(source, _append("a", {"k": [2]})) == (
        '{\n\t"a": [\n\t\t1,\n\t\t{\n\t\t\t"k": [\n\t\t\t\t2\n\t\t\t]\n\t\t}\n\t]\n}'
    )


def test_append_creates_a_missing_array() -> None:
    assert _apply('{"a": 1}', _append("b", "x")) == '{"a": 1, "b": ["x"]}'


def test_append_of_a_value_already_there_changes_nothing() -> None:
    assert backend.apply(PACKAGE, _append("files", "src")) is PACKAGE


def test_a_file_on_one_line_keeps_its_separators() -> None:
    assert _apply('{"a":1,"b":[1,2]}', _set("c", {"d": [1]})) == '{"a":1,"b":[1,2],"c":{"d":[1]}}'
    assert _apply('{"a" : 1}', _set("b", 2)) == '{"a" : 1, "b" : 2}'
    assert _apply("{}", _set("b.c", [1])) == '{"b": {"c": [1]}}'


def test_indentation_comes_from_the_file() -> None:
    source = '{\n    "a": {\n        "b": 1\n    }\n}\n'
    assert _apply(source, _set("c.d", 1)) == (
        '{\n    "a": {\n        "b": 1\n    },\n    "c": {\n        "d": 1\n    }\n}\n'
    )
    source = '{"a": {\n  "b": 1}}'  # the first object with lines shows the step
    assert _apply(source, _set("a.c", 2)) == '{"a": {\n  "b": 1,\n  "c": 2}}'


def test_a_duplicate_key_is_edited_where_it_counts() -> None:
    source = '{"a": {"x": 1}, "a": {"y": 2}}'
    assert _apply(source, _set("a.z", 3)) == '{"a": {"x": 1}, "a": {"y": 2, "z": 3}}'


_keys = st.text(st.sampled_from('ab"é\\'), min_size=1, max_size=3)
_scalars = st.one_of(
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(max_size=4),
)
_values = st.recursive(
    _scalars,
    lambda children: st.lists(children, max_size=3) | st.dictionaries(_keys, children, max_size=3),
    max_leaves=8,
)


@settings(max_examples=80)
@given(
    document=st.dictionaries(_keys, _values, max_size=4),
    indent=st.sampled_from([None, 2, 4, "\t"]),
    key=st.lists(_keys, min_size=1, max_size=3),
    value=_values,
    append=st.booleans(),
)
def test_edits_to_any_document(
    document: dict[str, Any], indent: Any, key: list[str], value: Any, append: bool
) -> None:
    source = json.dumps(document, indent=indent)
    op = _append(key, value) if append else _set(key, value, replace=True)
    try:
        result = backend.apply(source, op)  # checked as data inside
    except ConflictError:
        return  # a value on the way isn't an object or array
    assert backend.apply(result, op) == result
