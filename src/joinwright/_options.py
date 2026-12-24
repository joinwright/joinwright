"""Generator options: checking options dataclasses and building option values.

Each generator declares its options as a dataclass (ADR-0006). This module checks that a
class only uses supported field types and that its fields map to valid, unique CLI flags
(ADR-0007), and builds an options instance from a mapping for :func:`joinwright.run`.
"""

import dataclasses
import difflib
import types
import typing
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path, PurePath
from typing import Any, Literal

from joinwright.errors import GeneratorDefinitionError, OptionsError

__all__ = ["RESERVED_FLAGS", "OptionSpec", "build_options", "matches", "option_specs"]

Kind = Literal["str", "int", "float", "bool", "path", "enum", "list"]

RESERVED_FLAGS = frozenset(
    {
        "--help",
        "--dry-run",
        "--project",
        "--debug",
        "--no-local",
        "--no-format",
        "--overwrite",
        "--keep",
        "--restore",
    }
)
"""Flags that ``joinwright run`` uses itself, so generator options can't produce them."""

_SIMPLE_KINDS: dict[object, Kind] = {
    str: "str",
    int: "int",
    float: "float",
    bool: "bool",
    Path: "path",
}

_EXPECTED: dict[Kind, str] = {
    "str": "a str",
    "int": "an int",
    "float": "a float",
    "bool": "a bool",
    "path": "a Path",
    "list": "a list of str",
}


@dataclass(frozen=True)
class OptionSpec:
    """One option of a generator, as the CLI and :func:`build_options` see it.

    Args:
        name: The dataclass field name, e.g. ``"copyright_holder"``.
        kind: The kind of value.
        type: The field's type without ``| None``: e.g. ``int``, or the ``Enum`` subclass.
        optional: Whether ``None`` is accepted (the type was ``T | None``).
        required: Whether the field has no default.
        default: The default value; ``dataclasses.MISSING`` if required.
        help: Help text from ``field(metadata={"help": ...})``, or ``""``.
    """

    name: str
    kind: Kind
    type: Any
    optional: bool
    required: bool
    default: object
    help: str

    @property
    def flag(self) -> str:
        """The CLI flag, e.g. ``--copyright-holder``."""
        return "--" + self.name.replace("_", "-")

    @property
    def flags(self) -> tuple[str, ...]:
        """Every flag the option produces: ``--x`` and, for a ``bool``, ``--no-x``."""
        if self.kind == "bool":
            return (self.flag, "--no-" + self.flag[2:])
        return (self.flag,)


def _kind(tp: object) -> Kind | None:
    origin = typing.get_origin(tp)
    if origin is not None:  # a generic like list[str]; isinstance(list[str], type) is true
        return "list" if origin is list and typing.get_args(tp) == (str,) else None
    simple = _SIMPLE_KINDS.get(tp)
    if simple is not None:
        return simple
    if isinstance(tp, type) and issubclass(tp, Enum):
        return "enum"
    return None


def _describe(tp: object) -> str:
    """Show a type as it's written in code, e.g. ``int | None`` or ``dict[str, str]``."""
    origin = typing.get_origin(tp)
    if origin in (typing.Union, types.UnionType):
        return " | ".join(_describe(arg) for arg in typing.get_args(tp))
    if origin is None and isinstance(tp, type):
        return "None" if tp is type(None) else tp.__name__
    return str(tp)


def option_specs(cls: type[Any]) -> list[OptionSpec]:
    """Check an options dataclass and describe its options, in field order.

    Raises:
        GeneratorDefinitionError: if ``cls`` isn't a dataclass, a field has an unsupported
            type, or the fields' flags clash with each other or with ``run``'s own flags.
    """
    if not (isinstance(cls, type) and dataclasses.is_dataclass(cls)):
        if isinstance(cls, type):
            name = cls.__qualname__
            raise GeneratorDefinitionError(
                f"options must be a dataclass, and {name} isn't one; put @dataclass above it"
            )
        raise GeneratorDefinitionError(f"options must be a dataclass, not {cls!r}")
    try:
        hints = typing.get_type_hints(cls)
    except Exception as exc:
        raise GeneratorDefinitionError(
            f"can't resolve the field types of {cls.__name__}: {type(exc).__name__}: {exc}"
        ) from exc
    specs: list[OptionSpec] = []
    seen: dict[str, str] = {}
    for field in dataclasses.fields(cls):
        if not field.init:
            continue
        tp: object = hints[field.name]
        optional = False
        if typing.get_origin(tp) in (typing.Union, types.UnionType):
            args = typing.get_args(tp)
            non_none = [arg for arg in args if arg is not type(None)]
            if len(args) == 2 and len(non_none) == 1:
                optional, tp = True, non_none[0]
        kind = _kind(tp)
        if kind is None:
            raise GeneratorDefinitionError(
                f"option {field.name!r} of {cls.__name__} has unsupported type"
                f" {_describe(hints[field.name])}; supported: str, int, float, bool, Path,"
                " Enum subclasses, list[str], and any of these | None"
            )
        if field.default is not dataclasses.MISSING:
            default: object = field.default
        elif field.default_factory is not dataclasses.MISSING:
            default = field.default_factory()
        else:
            default = dataclasses.MISSING
        spec = OptionSpec(
            name=field.name,
            kind=kind,
            type=tp,
            optional=optional,
            required=default is dataclasses.MISSING,
            default=default,
            help=str(field.metadata.get("help", "")),
        )
        for flag in spec.flags:
            if flag in RESERVED_FLAGS:
                raise GeneratorDefinitionError(
                    f"option {field.name!r} of {cls.__name__} would use the flag {flag},"
                    " which `joinwright run` uses itself; rename the field"
                )
            if flag in seen:
                raise GeneratorDefinitionError(
                    f"options {seen[flag]!r} and {field.name!r} of {cls.__name__} both"
                    f" use the flag {flag}; rename one of them"
                )
            seen[flag] = field.name
        specs.append(spec)
    return specs


def matches(spec: OptionSpec, value: object) -> bool:
    """Whether ``value`` is valid for the option's type."""
    if value is None:
        return spec.optional
    match spec.kind:
        case "str":
            return isinstance(value, str)
        case "int":
            return isinstance(value, int) and not isinstance(value, bool)
        case "float":
            return isinstance(value, int | float) and not isinstance(value, bool)
        case "bool":
            return isinstance(value, bool)
        case "path":
            return isinstance(value, PurePath)
        case "enum":
            return isinstance(value, spec.type)
        case _:  # "list"
            return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _expected(spec: OptionSpec) -> str:
    expected = f"a {spec.type.__name__} member" if spec.kind == "enum" else _EXPECTED[spec.kind]
    return f"{expected} or None" if spec.optional else expected


def build_options[Opts](
    cls: type[Opts], values: Mapping[str, object] | Opts | None, *, generator: str
) -> Opts:
    """Build an instance of the options class ``cls``.

    Args:
        cls: The generator's options dataclass.
        values: An instance of ``cls`` (returned as is), a mapping from field names to
            values of the field's type (no string parsing), or ``None`` for no values.
        generator: The generator's name, for error messages.

    Raises:
        OptionsError: for unknown or missing options, values of the wrong type, or a
            ``ValueError`` raised by the class itself (e.g. in ``__post_init__``).
    """
    if isinstance(values, cls):
        return values
    if values is None:
        values = {}
    if not isinstance(values, Mapping):
        raise OptionsError(
            f"options for generator {generator!r} must be a mapping or an instance of"
            f" {cls.__name__},"
            f" not {type(values).__name__}"
        )
    specs = {spec.name: spec for spec in option_specs(cls)}
    for key in values:
        if key not in specs:
            message = f"generator {generator!r} has no option {key!r}."
            close = difflib.get_close_matches(str(key), specs, n=1)
            if close:
                message += f" Did you mean {close[0]!r}?"
            known = ", ".join(specs) or "(none)"
            raise OptionsError(f"{message} Its options: {known}.")
    missing = [name for name, spec in specs.items() if spec.required and name not in values]
    if missing:
        listed = ", ".join(repr(name) for name in missing)
        raise OptionsError(f"generator {generator!r} needs a value for: {listed}")
    for key, value in values.items():
        spec = specs[key]
        if not matches(spec, value):
            raise OptionsError(
                f"option {key!r} of generator {generator!r} must be {_expected(spec)},"
                f" not {type(value).__name__} {value!r}"
            )
    try:
        return cls(**values)
    except ValueError as exc:
        raise OptionsError(f"invalid options for generator {generator!r}: {exc}") from exc
