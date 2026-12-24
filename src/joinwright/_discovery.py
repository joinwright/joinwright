"""Finding generators: built-ins, installed packages and project-local files.

See ADR-0008 and ADR-0009. Sources are searched in order, and a later source wins a name
clash:

1. built-ins shipped with joinwright (:data:`joinwright._builtins.GENERATORS`),
2. installed packages, through the ``joinwright.generators`` entry point group; each entry
   point's name is the name of the generator it points at,
3. project-local files, ``<project>/.joinwright/generators/*.py``.
"""

import difflib
import hashlib
import importlib.metadata
import sys
import types
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from joinwright._exceptions import describe_exception
from joinwright._generators import Generator
from joinwright.errors import GeneratorLoadError, GeneratorNotFoundError

__all__ = ["ENTRY_POINT_GROUP", "LOCAL_DIR", "Discovery", "Found", "Source", "discover"]

ENTRY_POINT_GROUP = "joinwright.generators"
LOCAL_DIR = ".joinwright/generators"
_SOURCE_HASH = "__joinwright_source_hash__"

SourceKind = Literal["builtin", "package", "project"]
_ORDER: dict[SourceKind, int] = {"builtin": 0, "package": 1, "project": 2}


LIST_HINT = "Run 'joinwright list' to see all generators."
"""What to do about an unknown generator, if nothing says more about why it's unknown."""


@dataclass(frozen=True)
class Source:
    """Where a generator comes from.

    Args:
        kind: ``"builtin"``, ``"package"`` or ``"project"``.
        detail: For a package, its name and version (``"joinwright-fastapi 0.3.0"``); for a
            project-local file, its project-relative path. Empty for built-ins.
    """

    kind: SourceKind
    detail: str = ""

    @property
    def label(self) -> str:
        """How ``joinwright list`` shows the source, e.g. ``"project: .joinwright/…/x.py"``."""
        if self.kind == "builtin":
            return "built-in"
        if self.kind == "project":
            return f"project: {self.detail}"
        return self.detail

    @property
    def origin(self) -> str:
        """The source in running text: ``"built-in"``, a package or a file path."""
        return "built-in" if self.kind == "builtin" else self.detail


@dataclass(frozen=True)
class Found:
    """A generator and where it was found."""

    generator: Generator[Any]
    source: Source


@dataclass(frozen=True)
class _Problem:
    name: str | None  # the generator name it affects; None if unknown (a broken local file)
    warning: str
    error: str


@dataclass(frozen=True)
class Discovery:
    """The generators found in one discovery, and what went wrong on the way.

    Use :func:`discover` to create one.
    """

    generators: dict[str, Found]
    """The generator used for each name, after resolving clashes."""
    replaced: dict[str, tuple[Found, ...]] = field(default_factory=dict)
    """For each name with a clash, the generators that lost, earliest source first."""
    known_names: frozenset[str] = frozenset()
    """Every name seen, including ones that failed to load and packages not imported."""
    local_files: dict[str, tuple[str, ...]] = field(default_factory=dict)
    """For each name the project's own generators use, the files that define it."""
    empty_files: tuple[str, ...] = ()
    """The project's own files that loaded but define no generator."""
    _problems: tuple[_Problem, ...] = ()

    def get(self, name: str) -> Found:
        """Return the generator called ``name``.

        Raises:
            GeneratorLoadError: if a generator of that name exists but couldn't be loaded.
            GeneratorNotFoundError: if there's no generator of that name. The message
                suggests close names and mentions project-local files that failed to load.
        """
        found = self.generators.get(name)
        if found is not None:
            return found
        errors = [problem.error for problem in self._problems if problem.name == name]
        if errors:
            raise GeneratorLoadError("; ".join(errors))
        message = f"no generator named {name!r}."
        close = difflib.get_close_matches(name, sorted(self.known_names), n=1)
        if close:
            message += f" Did you mean {close[0]!r}?"
        broken = [problem.error for problem in self._problems if problem.name is None]
        if broken:
            message += " It may be defined in a file that failed to load: " + "; ".join(broken)
            files = "that file" if len(broken) == 1 else "those files"
            raise GeneratorNotFoundError(message, hint=f"Fix {files} and run again.")
        for path in self.empty_files:
            own_name = PurePosixPath(path).stem.replace("_", "-")
            if own_name == name.replace("_", "-"):
                message += f" {path} defines no generator."
                hint = f"Put @generator({own_name!r}) above its function."
                raise GeneratorNotFoundError(message, hint=hint)
        raise GeneratorNotFoundError(message, hint=LIST_HINT)

    def warnings(self, name: str | None = None, *, running: bool = False) -> list[str]:
        """Return warnings about name clashes and generators that failed to load.

        Args:
            name: Only warn about this generator (for ``show`` and ``run``). Files that
                failed to load are always reported, since the names they define are
                unknown. ``None`` warns about everything (for ``list``).
            running: Word clash warnings for a run: "running 'x' from …, which replaces …".
        """
        warnings: list[str] = []
        for clashing, losers in sorted(self.replaced.items()):
            if name is not None and clashing != name:
                continue
            winner = self.generators[clashing].source.origin
            replaces = _replaced_phrase(found.source for found in losers)
            if running:
                warnings.append(f"running {clashing!r} from {winner}, which replaces {replaces}.")
            else:
                warnings.append(f"generator {clashing!r} from {winner} replaces {replaces}.")
        for problem in self._problems:
            if name is None or problem.name in (None, name):
                warnings.append(problem.warning)
        return warnings

    def warnings_for_new(self, name: str, path: str) -> list[str]:
        """Return warnings about adding a project-local generator ``name`` in ``path``.

        That it replaces a built-in or a package's, and which of the project's files failed
        to load, since one of those may define the name already.
        """
        warnings = [problem.warning for problem in self._problems if problem.name is None]
        if name in self.generators:
            losers = (*self.replaced.get(name, ()), self.generators[name])
            replaces = _replaced_phrase(found.source for found in losers)
            warnings.append(f"generator {name!r} from {path} replaces {replaces}.")
        return warnings


def _replaced_phrase(sources: Iterable[Source]) -> str:
    sources = list(sources)
    builtin = any(source.kind == "builtin" for source in sources)
    others = [source.detail for source in sources if source.kind != "builtin"]
    if not others:
        return "the built-in one"
    if len(others) == 1 and not builtin:
        return f"the one from {others[0]}"
    parts = others + (["the built-in one"] if builtin else [])
    return "the ones from " + ", ".join(parts[:-1]) + " and " + parts[-1]


def discover(project: str | Path, *, name: str | None = None, local: bool = True) -> Discovery:
    """Find the generators available in ``project``.

    Args:
        project: The project root; project-local generators are in its
            ``.joinwright/generators/`` directory.
        name: If given, only installed packages that provide a generator with this name are
            imported (built-ins and project-local files are always loaded). This is what
            ``show`` and ``run`` use.
        local: Whether to load project-local generators (``--no-local`` turns this off).
    """
    root = Path(project)
    found: list[Found] = []
    problems: list[_Problem] = []
    known: set[str] = set()
    empty: list[str] = []

    from joinwright._builtins import GENERATORS

    found += [Found(gen, Source("builtin")) for gen in GENERATORS]

    for entry_point in _entry_points():
        known.add(entry_point.name)
        if name is None or entry_point.name == name:
            _load_entry_point(entry_point, found, problems)

    if local:
        directory = root / LOCAL_DIR
        if directory.is_dir():
            for path in sorted(directory.glob("*.py")):
                before = len(found) + len(problems)
                _load_local_file(path, root, found, problems)
                if len(found) + len(problems) == before:
                    empty.append(path.relative_to(root).as_posix())

    by_name: dict[str, list[Found]] = {}
    for item in found:
        by_name.setdefault(item.generator.name, []).append(item)
    known |= by_name.keys()

    generators: dict[str, Found] = {}
    replaced: dict[str, tuple[Found, ...]] = {}
    local_files: dict[str, tuple[str, ...]] = {}
    for gen_name, items in by_name.items():
        items.sort(key=lambda item: _ORDER[item.source.kind])
        files = [item.source.detail for item in items if item.source.kind == "project"]
        if files:
            local_files[gen_name] = tuple(dict.fromkeys(files))
        duplicates = _duplicates(items)
        if duplicates:
            where = " and ".join(item.source.origin for item in duplicates)
            problems.append(
                _Problem(
                    gen_name,
                    warning=f"skipping generator {gen_name!r}: it is defined twice, in {where}.",
                    error=f"generator {gen_name!r} is defined twice, in {where};"
                    " rename or remove one of them",
                )
            )
            continue
        generators[gen_name] = items[-1]
        if len(items) > 1:
            replaced[gen_name] = tuple(items[:-1])
    return Discovery(
        generators=generators,
        replaced=replaced,
        known_names=frozenset(known),
        local_files=local_files,
        empty_files=tuple(empty),
        _problems=tuple(problems),
    )


def _duplicates(items: Sequence[Found]) -> list[Found]:
    """Return the items from a source that provides the same name more than once."""
    for kind in _ORDER:
        same = [item for item in items if item.source.kind == kind]
        if len(same) > 1:
            return same
    return []


def _entry_points() -> list[importlib.metadata.EntryPoint]:
    entry_points = importlib.metadata.entry_points(group=ENTRY_POINT_GROUP)
    return sorted(entry_points, key=lambda ep: (ep.name, _package_label(ep)))


def _package_label(entry_point: importlib.metadata.EntryPoint) -> str:
    dist = entry_point.dist
    return f"{dist.name} {dist.version}" if dist is not None else entry_point.module


def _load_entry_point(
    entry_point: importlib.metadata.EntryPoint, found: list[Found], problems: list[_Problem]
) -> None:
    label = _package_label(entry_point)
    name = entry_point.name
    try:
        obj = entry_point.load()
    except (Exception, SystemExit) as exc:
        reason = describe_exception(exc)
        problems.append(
            _Problem(
                name,
                warning=f"skipping generator {name!r} from {label}: {reason}.",
                error=f"generator {name!r} from {label} could not be loaded: {reason}",
            )
        )
        return
    if not isinstance(obj, Generator):
        reason = (
            f"entry point {entry_point.value!r} points at a {type(obj).__name__!r} object,"
            " not a generator"
        )
        problems.append(
            _Problem(
                name,
                warning=f"skipping {name!r} from {label}: {reason}.",
                error=f"{name!r} from {label} can't be used: {reason}",
            )
        )
        return
    if obj.name != name:
        reason = f"its entry point is named {name!r}, but the generator is named {obj.name!r}"
        problems.append(
            _Problem(
                name,
                warning=f"skipping generator {obj.name!r} from {label}: {reason}.",
                error=f"generator {name!r} from {label} can't be used: {reason}",
            )
        )
        return
    found.append(Found(obj, Source("package", label)))


def _load_local_file(path: Path, root: Path, found: list[Found], problems: list[_Problem]) -> None:
    relative = path.relative_to(root).as_posix()
    try:
        module = _exec_file(path)
    except (Exception, SystemExit) as exc:
        reason = describe_exception(exc)
        problems.append(
            _Problem(
                None,
                warning=f"could not load {relative}: {reason}.",
                error=f"{relative} ({reason})",
            )
        )
        return
    seen: set[int] = set()
    for value in vars(module).values():
        # Only generators defined in this file, not ones it imports from elsewhere.
        if (
            isinstance(value, Generator)
            and value.function.__module__ == module.__name__
            and id(value) not in seen
        ):
            seen.add(id(value))
            found.append(Found(value, Source("project", relative)))


def _exec_file(path: Path) -> types.ModuleType:
    """Execute a project-local generator file as a module, or reuse it if unchanged.

    The file is compiled and run directly rather than imported, so no ``__pycache__`` is
    written into the project. The module is registered in ``sys.modules`` under a name
    unique to its path, because dataclasses and ``typing.get_type_hints`` look it up there.
    If the file's content hasn't changed since it was last executed in this process, the
    existing module is reused, so its classes (e.g. an options class) stay the same objects.
    """
    source = path.read_bytes()
    digest = hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:12]
    module_name = f"_joinwright_local_{digest}_{path.stem}"
    source_hash = hashlib.sha256(source).hexdigest()
    existing = sys.modules.get(module_name)
    if existing is not None and getattr(existing, _SOURCE_HASH, None) == source_hash:
        return existing
    module = types.ModuleType(module_name)
    module.__file__ = str(path)
    code = compile(source, str(path), "exec")
    sys.modules[module_name] = module
    try:
        exec(code, module.__dict__)
    except BaseException:
        del sys.modules[module_name]
        raise
    setattr(module, _SOURCE_HASH, source_hash)
    return module
