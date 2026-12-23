import dataclasses
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Optional, Union

import pytest

from joinwright._options import RESERVED_FLAGS, build_options, option_specs
from joinwright.errors import GeneratorDefinitionError, OptionsError


class Kind(Enum):
    MIT = "mit"
    APACHE = "apache-2.0"


@dataclass
class AllTypes:
    holder: str = field(metadata={"help": "Copyright holder."})
    year: int
    ratio: float = 0.5
    shout: bool = False
    out: Path = Path("LICENSE")
    kind: Kind = Kind.MIT
    tags: list[str] = field(default_factory=list)
    note: str | None = None
    count: Optional[int] = None  # noqa: UP045 - the old spelling is supported too
    _private: int = field(default=0, init=False)


@dataclass
class Validated:
    year: int

    def __post_init__(self) -> None:
        if self.year < 1970:
            raise ValueError(f"year must be 1970 or later, not {self.year}")


# --- option_specs ----------------------------------------------------------------------


def test_specs_describe_every_init_field_in_order() -> None:
    specs = option_specs(AllTypes)
    assert [(s.name, s.kind, s.optional, s.required) for s in specs] == [
        ("holder", "str", False, True),
        ("year", "int", False, True),
        ("ratio", "float", False, False),
        ("shout", "bool", False, False),
        ("out", "path", False, False),
        ("kind", "enum", False, False),
        ("tags", "list", False, False),
        ("note", "str", True, False),
        ("count", "int", True, False),
    ]


def test_spec_details() -> None:
    specs = {spec.name: spec for spec in option_specs(AllTypes)}
    assert specs["holder"].help == "Copyright holder."
    assert specs["holder"].default is dataclasses.MISSING
    assert specs["year"].help == ""
    assert specs["kind"].type is Kind
    assert specs["kind"].default is Kind.MIT
    assert specs["tags"].default == []
    assert specs["note"].type is str
    assert specs["holder"].flags == ("--holder",)
    assert specs["shout"].flags == ("--shout", "--no-shout")


def test_flags_use_kebab_case() -> None:
    @dataclass
    class Options:
        copyright_holder: str

    assert option_specs(Options)[0].flag == "--copyright-holder"


def test_string_annotations_are_resolved() -> None:
    @dataclass
    class Options:
        year: "int"

    assert option_specs(Options)[0].kind == "int"


def test_unresolvable_annotations_are_a_definition_error() -> None:
    @dataclass
    class Options:
        year: "NoSuchType"  # type: ignore[name-defined]  # noqa: F821

    with pytest.raises(GeneratorDefinitionError, match=r"can't resolve the field types of Options"):
        option_specs(Options)


def test_options_must_be_a_dataclass() -> None:
    class NotADataclass:
        year: int

    with pytest.raises(GeneratorDefinitionError, match=r"NotADataclass isn't one; put @dataclass"):
        option_specs(NotADataclass)
    with pytest.raises(GeneratorDefinitionError, match=r"options must be a dataclass"):
        option_specs(AllTypes(holder="a", year=1))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("annotation", "shown"),
    [
        (dict[str, str], "dict[str, str]"),
        (list[int], "list[int]"),
        (tuple[str, ...], "tuple[str, ...]"),
        (Union[int, str], "int | str"),  # noqa: UP007
        (int | str | None, "int | str | None"),
        (bytes, "bytes"),
        (PurePosixPath, "PurePosixPath"),
    ],
)
def test_unsupported_types_are_a_definition_error(annotation: object, shown: str) -> None:
    Options = dataclasses.make_dataclass("Options", [("value", annotation)])
    with pytest.raises(
        GeneratorDefinitionError,
        match=re.escape(f"option 'value' of Options has unsupported type {shown};"),
    ):
        option_specs(Options)


@pytest.mark.parametrize(
    ("field_name", "flag"),
    [("dry_run", "--dry-run"), ("project", "--project"), ("local", "--no-local")],
)
def test_reserved_flags_are_a_definition_error(field_name: str, flag: str) -> None:
    annotation = bool if field_name == "local" else str
    Options = dataclasses.make_dataclass("Options", [(field_name, annotation)])
    with pytest.raises(GeneratorDefinitionError, match=rf"would use the flag {flag}"):
        option_specs(Options)


def test_reserved_flags_include_runs_own_flags() -> None:
    assert {"--dry-run", "--project", "--no-local", "--no-format", "--help"} <= RESERVED_FLAGS


def test_clashing_flags_are_a_definition_error() -> None:
    @dataclass
    class Options:
        color: bool = True
        no_color: bool = False

    with pytest.raises(
        GeneratorDefinitionError,
        match=r"options 'color' and 'no_color' of Options both use the flag --no-color",
    ):
        option_specs(Options)


# --- build_options ---------------------------------------------------------------------


def test_builds_from_a_mapping() -> None:
    options = build_options(
        AllTypes,
        {"holder": "Ada", "year": 2026, "kind": Kind.APACHE, "tags": ["a"], "ratio": 1},
        generator="g",
    )
    assert options == AllTypes(holder="Ada", year=2026, kind=Kind.APACHE, tags=["a"], ratio=1)


def test_an_instance_is_returned_as_is() -> None:
    options = AllTypes(holder="Ada", year=2026)
    assert build_options(AllTypes, options, generator="g") is options


def test_none_means_no_values() -> None:
    @dataclass
    class Defaults:
        shout: bool = False

    assert build_options(Defaults, None, generator="g") == Defaults()


def test_none_is_accepted_for_optional_fields() -> None:
    options = build_options(AllTypes, {"holder": "a", "year": 1, "note": None}, generator="g")
    assert options.note is None


def test_other_types_of_values_are_rejected() -> None:
    with pytest.raises(
        OptionsError,
        match=r"for generator 'g' must be a mapping or an instance of AllTypes, not Validated",
    ):
        build_options(AllTypes, Validated(year=2000), generator="g")


def test_unknown_option_suggests_a_close_name() -> None:
    with pytest.raises(
        OptionsError,
        match=r"generator 'g' has no option 'holdr'\. Did you mean 'holder'\? Its options: holder,",
    ):
        build_options(AllTypes, {"holdr": "Ada"}, generator="g")


def test_unknown_option_without_options() -> None:
    @dataclass
    class Empty:
        pass

    with pytest.raises(OptionsError, match=r"has no option 'x'\. Its options: \(none\)\.$"):
        build_options(Empty, {"x": 1}, generator="g")


def test_missing_required_options_are_listed() -> None:
    with pytest.raises(OptionsError, match=r"generator 'g' needs a value for: 'holder', 'year'"):
        build_options(AllTypes, {}, generator="g")


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"year": "2026"}, r"option 'year' of generator 'g' must be an int, not str '2026'"),
        ({"year": True}, r"option 'year' .* must be an int, not bool True"),
        ({"ratio": "1"}, r"option 'ratio' .* must be a float, not str"),
        ({"ratio": False}, r"option 'ratio' .* must be a float, not bool"),
        ({"shout": 1}, r"option 'shout' .* must be a bool, not int 1"),
        ({"out": "LICENSE"}, r"option 'out' .* must be a Path, not str"),
        ({"kind": "mit"}, r"option 'kind' .* must be a Kind member, not str 'mit'"),
        ({"tags": "a"}, r"option 'tags' .* must be a list of str, not str 'a'"),
        ({"tags": ["a", 1]}, r"option 'tags' .* must be a list of str, not list"),
        ({"note": 1}, r"option 'note' .* must be a str or None, not int 1"),
        ({"holder": None}, r"option 'holder' .* must be a str, not NoneType None"),
    ],
)
def test_values_of_the_wrong_type_are_rejected(values: dict[str, object], message: str) -> None:
    with pytest.raises(OptionsError, match=message):
        build_options(AllTypes, {"holder": "Ada", "year": 2026, **values}, generator="g")


def test_value_errors_from_the_class_are_options_errors() -> None:
    with pytest.raises(
        OptionsError, match=r"invalid options for generator 'g': year must be 1970 or later"
    ):
        build_options(Validated, {"year": 1900}, generator="g")


def test_options_error_is_a_value_error() -> None:
    with pytest.raises(ValueError):
        build_options(Validated, {}, generator="g")
