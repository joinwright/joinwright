import dataclasses
from enum import Enum
from pathlib import Path, PurePosixPath

import pytest
from hypothesis import given
from hypothesis import strategies as st

from joinwright.errors import ManifestError, PlanError
from joinwright.manifest import FileRecord, Manifest, RunKey, dumps, hash_text, loads

HASH = "sha256:" + "0" * 64
ROUTE = RunKey("route", (("name", "invoices"),))


class Color(Enum):
    RED = "red"


def test_hash_ignores_line_ending_style() -> None:
    assert hash_text("a\r\nb\r\n") == hash_text("a\nb\n")
    assert hash_text("a\n") != hash_text("a\n\n")
    assert hash_text("") == (
        "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )


def test_run_key_normalizes_values() -> None:
    key = RunKey.create(
        "gen",
        {
            "path": PurePosixPath("a/b"),
            "color": Color.RED,
            "tags": ["x", "y"],
            "count": 2,
            "ratio": 0.5,
            "flag": False,
            "unset": None,
        },
    )
    assert key == RunKey(
        "gen",
        (
            ("color", "red"),
            ("count", 2),
            ("flag", False),
            ("path", "a/b"),
            ("ratio", 0.5),
            ("tags", ("x", "y")),
        ),
    )
    assert key.describe() == (
        "gen --color red --count 2 --no-flag --path a/b --ratio 0.5 --tags x --tags y"
    )


def test_run_key_describes_true_flags_and_quotes_values() -> None:
    key = RunKey.create("gen", {"dry_ish": True, "holder": "Ada Lovelace"})
    assert key.describe() == "gen --dry-ish --holder 'Ada Lovelace'"


@pytest.mark.parametrize("generator", ["", None])
def test_run_key_needs_a_generator(generator: str) -> None:
    with pytest.raises(PlanError, match="a run needs a generator name"):
        RunKey.create(generator)


def test_run_key_rejects_values_it_cant_record() -> None:
    with pytest.raises(PlanError, match=r"option 'when' of generator 'gen' can't be recorded"):
        RunKey.create("gen", {"when": object()})


def test_run_key_from_options_leaves_out_defaults() -> None:
    @dataclasses.dataclass
    class Options:
        name: str
        prefix: str = "/"
        tags: list[str] = dataclasses.field(default_factory=list)
        path: Path | None = None

    explicit = RunKey.from_options("route", Options, Options("x", prefix="/", tags=[]))
    assert explicit == RunKey("route", (("name", "x"),))
    changed = RunKey.from_options("route", Options, Options("x", "/v1", ["a"], Path("p")))
    assert changed == RunKey(
        "route", (("name", "x"), ("path", "p"), ("prefix", "/v1"), ("tags", ("a",)))
    )


def test_dumps_writes_sorted_readable_toml() -> None:
    other = RunKey("route", (("name", "users"),))
    manifest = Manifest(
        {
            "b.py": FileRecord("b.py", HASH, (other, ROUTE), removed=True, stale=True),
            "a.py": FileRecord("a.py", HASH, (RunKey("license"),)),
        }
    )
    assert dumps(manifest) == (
        "# What joinwright generated in this project, so it can update its own output and\n"
        "# protect your edits. Written by joinwright; commit it with your code.\n"
        "version = 1\n"
        "\n"
        "[[files]]\n"
        'path = "a.py"\n'
        f'hash = "{HASH}"\n'
        'runs = [{ generator = "license" }]\n'
        "\n"
        "[[files]]\n"
        'path = "b.py"\n'
        f'hash = "{HASH}"\n'
        "runs = [\n"
        '  { generator = "route", options = { name = "invoices" } },\n'
        '  { generator = "route", options = { name = "users" } },\n'
        "]\n"
        "removed = true\n"
        "stale = true\n"
    )


def test_dumps_an_empty_manifest() -> None:
    assert dumps(Manifest()).endswith("version = 1\n")
    assert loads(dumps(Manifest())) == Manifest()


option_values = st.one_of(
    st.text(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=False),
    st.lists(st.text(), max_size=3).map(tuple),
)


@given(
    path=st.text(min_size=1),
    options=st.dictionaries(st.text(min_size=1), option_values, max_size=3),
)
def test_round_trip(path: str, options: dict[str, object]) -> None:
    run = RunKey.create("gen", options)
    manifest = Manifest({path: FileRecord(path, HASH, (run,))})
    text = dumps(manifest)
    assert loads(text) == manifest
    assert dumps(loads(text)) == text


@pytest.mark.parametrize(
    ("value", "toml"),
    [(float("inf"), "inf"), (float("-inf"), "-inf"), ("tab\there\x01", '"tab\\there\\u0001"')],
)
def test_special_values(value: object, toml: str) -> None:
    text = dumps(Manifest({"a": FileRecord("a", HASH, (RunKey.create("g", {"v": value}),))}))
    assert f"options = {{ v = {toml} }}" in text
    assert loads(text).files["a"].runs[0].options == (("v", value),)


def test_nan_cant_be_recorded() -> None:
    with pytest.raises(PlanError, match="NaN isn't equal to itself"):
        RunKey.create("g", {"v": float("nan")})
    with pytest.raises(ManifestError, match="NaN isn't equal to itself"):
        loads(_file(runs='[{ generator = "g", options = { v = nan } }]'))


def test_quoted_option_names() -> None:
    run = RunKey.create("g", {"odd key": 1})
    text = dumps(Manifest({"a": FileRecord("a", HASH, (run,))}))
    assert 'options = { "odd key" = 1 }' in text
    assert loads(text).files["a"].runs == (run,)


def test_a_newer_version_is_an_error() -> None:
    with pytest.raises(ManifestError, match=r"has version 2, but this joinwright \(") as info:
        loads("version = 2\n")
    assert info.value.hint == "Upgrade joinwright to work on this project."


def _file(**fields: object) -> str:
    entry = {"path": '"a.py"', "hash": f'"{HASH}"', "runs": '[{ generator = "g" }]', **fields}
    lines = [f"{key} = {value}" for key, value in entry.items() if value is not None]
    return "version = 1\n[[files]]\n" + "\n".join(lines) + "\n"


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("version = ", "Invalid value (at end of document)"),
        ("", "'version' must be 1, not None"),
        ("version = true", "'version' must be 1, not True"),
        ("version = 0", "'version' must be 1, not 0"),
        ("version = 1\nextra = 1", "unknown field 'extra' in the top level"),
        ("version = 1\nfiles = 1", "'files' in the top level must be an array"),
        ("version = 1\nfiles = [1]", "files[0] must be a table"),
        (_file(mode='"x"'), "unknown field 'mode' in files[0]"),
        (_file(path=None), "files[0].path must be a non-empty string, not None"),
        (_file(hash='"md5:x"'), "files[0].hash must be 'sha256:' and 64 hex digits"),
        (_file(runs="[]"), "files[0].runs must list at least one run"),
        (_file(runs="[1]"), "files[0].runs[0] must be a table like"),
        (_file(runs='[{ generator = "g", x = 1 }]'), "unknown field 'x' in files[0].runs[0]"),
        (_file(runs='[{ generator = "g", options = 1 }]'), "files[0].runs[0].options must be"),
        (
            _file(runs='[{ generator = "g", options = { a = { b = 1 } } }]'),
            "files[0].runs[0]: option 'a' of generator 'g' can't be recorded",
        ),
        (_file(removed='"yes"'), "files[0].removed must be true or false, not 'yes'"),
        (_file() + _file().removeprefix("version = 1\n"), "files[1]: 'a.py' is recorded twice"),
    ],
)
def test_invalid_manifests(text: str, problem: str) -> None:
    with pytest.raises(ManifestError) as info:
        loads(text)
    assert str(info.value).startswith(f"Can't read .joinwright/manifest.toml: {problem}")
    assert info.value.hint == (
        "Fix it, or restore it from version control; joinwright won't overwrite a manifest"
        " it can't read."
    )
