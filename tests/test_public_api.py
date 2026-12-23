"""The public API (ADR-0029): what it is, and that it can be used without private modules.

A name added here is a promise. Remove or rename one only as ADR-0029 says.
"""

import dataclasses
import importlib
import inspect
import pkgutil
import re
import typing
from collections.abc import Iterator
from pathlib import Path

import pytest

import joinwright
from joinwright.testing import assert_snapshot

ROOT = Path(__file__).parent.parent

PUBLIC = {
    "joinwright": """
        Context FileChange Formatter Generator GeneratorFunction JoinwrightError Kept
        NoOptions OnHandEdit Operation Plan Result Skipped Templates __version__ anchors
        execute generator ops run
    """,
    "joinwright.anchors": "Anchor Class Function Module Statement Variable",
    "joinwright.backends": "EditBackend",
    "joinwright.errors": """
        AmbiguousAnchorError AnchorError AnchorNotFoundError BackendError ConflictError
        FormatError GeneratorDefinitionError GeneratorError GeneratorFailedError
        GeneratorLoadError GeneratorNotFoundError HandEditError InvalidPathError
        JoinwrightError ManifestError NotApplicableError OptionsError ParseError PlanError
        TemplateError TemplateNotFoundError UnsupportedOperationError WorkspaceError
        WriteError
    """,
    "joinwright.ops": """
        AddDependency AddImport AppendToArray AppendToList Comment ConfigValue CreateFile
        CreateOnce InsertInto Position Render ReplaceRegion SetKey
    """,
    "joinwright.testing": "Project UPDATE_SNAPSHOTS assert_snapshot",
}
EXPORTS = [(module, name) for module, names in PUBLIC.items() for name in names.split()]

# Only joinwright creates a Context, so the workspace it takes is not public.
INTERNAL_SIGNATURES = {"Context.__init__"}

# joinwright creates these too, or they have no constructor, so theirs isn't promised.
NOT_CONSTRUCTED = {"Context", "EditBackend", "FileChange", "Generator", "Kept", "Result", "Skipped"}


def test_public_modules() -> None:
    found = {"joinwright"}
    for module in pkgutil.walk_packages(joinwright.__path__, "joinwright."):
        if not any(part.startswith("_") for part in module.name.split(".")):
            found.add(module.name)
    assert found == set(PUBLIC)


@pytest.mark.parametrize("module", PUBLIC)
def test_public_names(module: str) -> None:
    assert sorted(importlib.import_module(module).__all__) == sorted(PUBLIC[module].split())


def _signatures(name: str, value: object) -> Iterator[tuple[str, object]]:
    """The functions, methods and properties of an exported name that a caller can use."""
    if inspect.isfunction(value):
        yield name, value
    if inspect.isclass(value):
        for key, member in vars(value).items():
            if key.startswith("_") and key not in ("__init__", "__call__"):
                continue
            target = member.fget if isinstance(member, property) else member
            target = getattr(target, "__func__", target)  # a class method's function
            if inspect.isfunction(target):
                yield f"{name}.{key}", target


def _types(annotation: object) -> Iterator[object]:
    """``annotation`` and the types inside it."""
    yield annotation
    if isinstance(annotation, list):  # a Callable's parameters
        for item in annotation:
            yield from _types(item)
    for arg in typing.get_args(annotation):
        yield from _types(arg)
    if isinstance(origin := typing.get_origin(annotation), typing.TypeAliasType):
        yield from _types(origin)


PUBLIC_OBJECTS = [getattr(importlib.import_module(module), name) for module, name in EXPORTS]


def _private(annotation: object) -> set[str]:
    """The joinwright types in ``annotation`` that aren't public."""
    return {
        str(getattr(part, "__name__", part))
        for part in _types(annotation)
        if str(getattr(part, "__module__", "")).startswith("joinwright")
        and not isinstance(part, typing.TypeVar)
        and not any(part is public for public in PUBLIC_OBJECTS)
        and typing.get_origin(part) is None
    }


@pytest.mark.parametrize(("module", "name"), EXPORTS)
def test_public_signatures_use_public_types(module: str, name: str) -> None:
    value = getattr(importlib.import_module(module), name)
    private = {}
    for label, function in _signatures(name, value):
        if label not in INTERNAL_SIGNATURES:
            hints = typing.get_type_hints(function)
            private[label] = {found for hint in hints.values() for found in _private(hint)}
    if dataclasses.is_dataclass(value):
        hints = typing.get_type_hints(value)
        private[f"{name} fields"] = {found for hint in hints.values() for found in _private(hint)}
    assert {label: found for label, found in private.items() if found} == {}


def _parameters(function: object) -> str:
    """The signature without its types, which Python versions write differently."""
    assert callable(function)
    signature = inspect.signature(function)
    parameters = [p.replace(annotation=p.empty) for p in signature.parameters.values()]
    return str(signature.replace(parameters=parameters, return_annotation=signature.empty))


def _attributes(cls: type) -> list[str]:
    """The public attributes a class declares, or sets in its ``__init__``."""
    declared = list(inspect.get_annotations(cls))
    if "__init__" in vars(cls):
        declared += re.findall(
            r"^\s*self\.(\w+)\b.*? = ", inspect.getsource(vars(cls)["__init__"]), re.M
        )
    return [name for name in declared if not name.startswith("_")]


def _describe(name: str, value: object) -> Iterator[str]:
    """What callers rely on: base classes, parameters, defaults, properties and fields."""
    if isinstance(value, typing.TypeAliasType):
        yield f"type {name} = {value.__value__}"
    elif inspect.isclass(value):
        yield f"class {name}({', '.join(base.__name__ for base in value.__bases__)})"
        if dataclasses.is_dataclass(value):
            fields = [field.name for field in dataclasses.fields(value)]
            yield f"    fields: {', '.join(fields) or '(none)'}"
        elif attributes := _attributes(value):
            yield f"    attributes: {', '.join(attributes)}"
        for label, function in _signatures(name, value):
            method = label.removeprefix(f"{name}.")
            if isinstance(vars(value)[method], property):
                yield f"    {method}"
            elif method != "__init__" or name not in NOT_CONSTRUCTED:
                yield f"    {method}{_parameters(function)}"
    elif inspect.isfunction(value):
        yield f"{name}{_parameters(value)}"
    elif typing.get_origin(value) is not None:
        yield f"{name} = {value}"
    else:
        yield name  # a module, or a string


def test_public_signatures() -> None:
    """A change in the snapshot is a change to what ADR-0029 promises."""
    lines = []
    for module, names in PUBLIC.items():
        lines += [f"# {module}", ""]
        for name in sorted(names.split()):
            lines += _describe(name, getattr(importlib.import_module(module), name))
        lines.append("")
    assert_snapshot("\n".join(lines), ROOT / "tests" / "snapshots" / "public-api.txt")


@pytest.mark.parametrize(("module", "name"), EXPORTS)
def test_public_names_have_docstrings(module: str, name: str) -> None:
    value = getattr(importlib.import_module(module), name)
    if inspect.isclass(value) or inspect.isfunction(value) or inspect.ismodule(value):
        assert value.__doc__
        # A dataclass without one gets its signature.
        assert not value.__doc__.startswith(f"{name}(")


def test_only_public_modules_are_used_outside_the_package() -> None:
    """The docs, the examples, and what ``new-generator`` creates."""
    paths = [ROOT / "README.md", *ROOT.glob("docs/*.md")]  # an ADR says what was true then
    for directory in ("examples", ".joinwright", "src"):
        suffixes = (".j2",) if directory == "src" else (".md", ".py", ".j2")
        paths += [p for p in ROOT.joinpath(directory).rglob("*") if p.suffix in suffixes]
    checked = 0
    for path in paths:
        text = path.read_text(encoding="utf-8")
        for module in re.findall(r"(?:from|import) (joinwright(?:\.\w+)*)\b", text):
            checked += 1
            assert module in PUBLIC, f"{path} imports {module}"
        for module, names in re.findall(
            r"from (joinwright(?:\.\w+)*) import (\([^)]*\)|[^\n;`#]*)", text
        ):
            private = re.findall(r"(?<!\w)_(?!_)\w+", names)  # __version__ is public
            assert not private, f"{path} imports {private} from {module}"
    assert checked > 20
