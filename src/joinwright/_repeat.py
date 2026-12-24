"""Repeating the recorded runs, and forgetting them (ADR-0031).

``joinwright regenerate`` calls :func:`repeat`, and ``joinwright forget`` calls :func:`forget`.
The runs are the ones the manifest's entries name.
"""

import shlex
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from joinwright._batch import Batch
from joinwright._diff import unified_diff
from joinwright._discovery import LIST_HINT, Discovery, Found, discover
from joinwright._engine import OnHandEdit, Result
from joinwright._formatting import Formatter, load_formatter
from joinwright._generators import Generator
from joinwright._manifest import (
    MANIFEST_PATH,
    EditRecord,
    FileRecord,
    Manifest,
    OptionValue,
    RunKey,
    dumps,
    loads,
    sorted_runs,
)
from joinwright._options import OptionSpec, matches, option_specs
from joinwright._regenerate import Kept, Regeneration, Skipped, Stale, Yielded, stale_warning
from joinwright._runner import repeat_found
from joinwright._setups import Setup
from joinwright._workspace import Workspace
from joinwright.backends._base import default_registry
from joinwright.errors import (
    ConflictError,
    GeneratorError,
    GeneratorFailedError,
    GeneratorNotFoundError,
    JoinwrightError,
    OptionsError,
)

__all__ = [
    "Forgotten",
    "Repeated",
    "Report",
    "find_runs",
    "forget",
    "has_runs",
    "recorded_runs",
    "repeat",
]


@dataclass(frozen=True)
class Repeated:
    """One repeated run.

    Args:
        recorded: The run as it was recorded.
        run: The run as it's recorded now.
        paths: The files it changed.
    """

    recorded: RunKey
    run: RunKey
    paths: tuple[str, ...]


@dataclass(frozen=True)
class Report:
    """What :func:`repeat` did.

    Args:
        repeated: The repeated runs, in order.
        left: How many runs were skipped, because everything they made is marked as no longer
            generated.
        result: What changed in the project, all runs together.
        stale: What the runs no longer generate, and none had noted before.
    """

    repeated: tuple[Repeated, ...]
    left: int
    result: Result
    stale: tuple[Stale, ...]


@dataclass(frozen=True)
class Forgotten:
    """What :func:`forget` dropped: the runs, and how many entries are no longer recorded.

    ``shared`` entries stay, since other runs made them as well.
    """

    runs: tuple[RunKey, ...]
    files: int
    edits: int
    shared: int


def recorded_runs(manifest: Manifest) -> tuple[RunKey, ...]:
    """The runs that ``manifest`` has entries of, in its order."""
    runs = {run for record in manifest.files.values() for run in record.runs}
    return sorted_runs(runs | {edit.run for edit in manifest.edits})


def has_runs(workspace: Workspace, generator: str) -> bool:
    """Whether the project's manifest has a run of ``generator``."""
    return any(run.generator == generator for run in recorded_runs(_manifest(workspace)))


def _live_runs(manifest: Manifest) -> set[RunKey]:
    """The runs that have an entry that's not marked as no longer generated."""
    runs = {run for record in manifest.files.values() if not record.stale for run in record.runs}
    return runs | {edit.run for edit in manifest.edits if not edit.stale}


def _manifest(workspace: Workspace) -> Manifest:
    text = workspace.read(MANIFEST_PATH)
    return Manifest() if text is None else loads(text)


# --- repeating ---------------------------------------------------------------------------


@dataclass
class _Problem:
    """Why a run can't be repeated, and what to do about it."""

    runs: tuple[RunKey, ...]
    error: JoinwrightError
    hint: str | None

    def text(self) -> str:
        lines = [f"  {run.describe()}" for run in self.runs]
        message = str(self.error)
        message = message[:1].upper() + message[1:]
        if isinstance(self.error, GeneratorFailedError) and self.error.location:
            message += f"\n  in {self.error.location}"
        told = [line for line in message.split("\n") if line != "Nothing was written."]
        told += (self.hint or "").split("\n") if self.hint else []
        return "\n".join([*lines, *(f"    {line}" if line else "" for line in told)])


@dataclass
class _Repetition:
    """A recorded run to repeat, with what's known about it so far."""

    recorded: RunKey
    options: dict[str, object]
    found: Found
    changed: bool = False  # by flags on the command line
    key: RunKey | None = None
    yielded: list[Yielded] = field(default_factory=list)
    paths: set[str] = field(default_factory=set)


class _Generators:
    """The generators that the runs need, each looked for once."""

    def __init__(self, workspace: Workspace, *, local: bool) -> None:
        self._root = workspace.root
        self._local = local
        self._discoveries: dict[str, Discovery] = {}

    def get(self, name: str) -> Found:
        """Find a generator, or raise why it can't be used, as :meth:`Discovery.get` does."""
        if name not in self._discoveries:
            self._discoveries[name] = discover(self._root, name=name, local=self._local)
        return self._discoveries[name].get(name)

    def warnings(self) -> list[str]:
        return [
            warning
            for name, discovery in self._discoveries.items()
            for warning in discovery.warnings(name, running=True)
        ]

    def missing(self, run: RunKey, error: GeneratorError) -> _Problem:
        """The problem of a run whose generator can't be used."""
        hint = error.hint
        if isinstance(error, GeneratorNotFoundError) and hint == LIST_HINT:
            hint = (
                "Install the package it came from,"
                if self._local
                else "If it's one of the project's own, run without --no-local. Otherwise,"
                " install the package it came from,"
            )
            hint += (
                f" or remove what the run made:\njoinwright forget --prune {run.describe()}\n"
                "Or drop only its record, and keep the files. joinwright can't remove them after"
                f" that:\njoinwright forget {run.describe()}"
            )
        return _Problem((run,), error, hint)


def repeat(
    workspace: Workspace,
    generator: str | None = None,
    *,
    options: Mapping[str, object] | None = None,
    dry_run: bool,
    local: bool = True,
    formatting: bool = True,
    on_hand_edit: OnHandEdit = "stop",
    restore: bool = False,
) -> Report:
    """Repeat the recorded runs, with the options they had.

    All of them happen in memory, and are written once if none fails.

    Args:
        workspace: The project.
        generator: Only repeat this generator's runs.
        options: With ``generator``, options given on the command line, as values of their
            types. Those in the generator's ``identity`` choose the run, and the others change it.
        dry_run: If true, write nothing.
        local: Whether to run the project's own code, as for :func:`joinwright.run`.
        formatting: Whether to format, as for :func:`joinwright.run`.
        on_hand_edit: What to do with files changed by hand, as for :func:`joinwright.run`.
        restore: Whether to write files that were deleted by hand again.

    Raises:
        OptionsError: if ``options`` don't choose one run, or aren't valid.
        ConflictError: if hand edits and conflicts stop runs, and nothing else does.
        JoinwrightError: if runs can't be repeated for other reasons, listing all of them.
    """
    manifest = _manifest(workspace)
    recorded = [
        run for run in recorded_runs(manifest) if generator is None or run.generator == generator
    ]
    live = _live_runs(manifest)
    runs = [run for run in recorded if run in live]
    left = len(recorded) - len(runs)
    generators = _Generators(workspace, local=local)
    if generator is not None and not recorded:
        generators.get(generator)
        raise OptionsError(
            f"no runs of {generator!r} are recorded in {MANIFEST_PATH}, so there's nothing to"
            f" repeat. Run it with 'joinwright run {generator}'"
        )
    if options and generator is not None:
        found = generators.get(generator)
        if not runs:
            raise OptionsError(
                f"no recorded run of {generator!r} still makes anything. For a new one, use"
                f" 'joinwright run {generator}'"
            )
        runs, values = _choose(found.generator, runs, options)
        repetitions, problems = _prepare(runs, generators, values)
    else:
        repetitions, problems = _prepare(runs, generators, {})
    formatters = _Formatters(workspace, enabled=formatting and local)
    batch = Batch(
        start=manifest,
        original=workspace.original,
        waiting={item.recorded for item in repetitions},
        current=RunKey(""),
    )
    outcome = _Outcome()

    def perform(item: _Repetition) -> None:
        batch.begin(item.recorded)
        before = workspace.snapshot()
        try:
            item.key, result, regen = repeat_found(
                item.found,
                workspace,
                item.key or item.recorded,
                options=item.options,
                formatter=formatters.current(),
                on_hand_edit=on_hand_edit,
                restore=restore,
                batch=None if item.changed else batch,
            )
        except JoinwrightError as exc:
            workspace.restore(before)
            outdated = isinstance(exc, OptionsError) and any(_outdated(item))
            if item.changed and not outdated:  # it's about the change, and there's only this run
                raise
            problems.append(_failed(item, exc, runs))
            return
        item.yielded = regen.yielded
        for path, text in workspace.snapshot().items():
            old = before[path] if path in before else workspace.original(path)
            if text != old and path != MANIFEST_PATH:
                item.paths.add(path)
        outcome.add(result, regen)

    ordered = _in_order(repetitions, manifest)
    for item in ordered:
        perform(item)
    # A run may have left something to one that then stopped making it, or have edited a file
    # that a later one replaced. Those are repeated once more; the others are done.
    for _ in ordered:
        again = (
            [] if problems else [item for item in ordered if _unfinished(item, workspace, batch)]
        )
        if not again:
            break
        for item in again:
            perform(item)
    if problems:
        raise _error(problems, runs)
    result, stale = outcome.result(workspace, generators.warnings(), dry_run=dry_run)
    if not dry_run:
        workspace.commit()
    repeated = tuple(
        Repeated(item.recorded, item.key or item.recorded, tuple(sorted(item.paths)))
        for item in ordered
    )
    return Report(repeated, left, result, stale)


class _Formatters:
    """The project's formatter, as the runs so far leave its configuration."""

    def __init__(self, workspace: Workspace, *, enabled: bool) -> None:
        self._workspace = workspace
        self._enabled = enabled
        self._loaded = load_formatter(workspace.root) if enabled else None
        self._text: str | None = None  # of pyproject.toml, once a run changed it

    def current(self) -> Formatter | None:
        if self._enabled:
            changes = self._workspace.changes()
            text = next((c.after for c in changes if c.path == "pyproject.toml"), None)
            if text != self._text:
                self._loaded = load_formatter(self._workspace.root, text)
                self._text = text
        return self._loaded


@dataclass
class _Outcome:
    """The results of the runs, put together."""

    kept: dict[Kept, None] = field(default_factory=dict)
    skipped: dict[Skipped, None] = field(default_factory=dict)
    warnings: dict[str, None] = field(default_factory=dict)
    stale: list[Stale] = field(default_factory=list)
    adopted: int = 0

    def add(self, result: Result, regen: Regeneration) -> None:
        self.kept |= dict.fromkeys(result.kept)
        self.skipped |= dict.fromkeys(result.skipped)
        self.warnings |= dict.fromkeys(result.warnings)
        self.stale += regen.stale
        self.adopted += result.recorded

    def result(
        self, workspace: Workspace, warnings: list[str], *, dry_run: bool
    ) -> tuple[Result, tuple[Stale, ...]]:
        manifest = _manifest(workspace)
        # Not what a later run made after all.
        stale = tuple(item for item in self.stale if _is_stale(item.record, manifest))
        everything = workspace.changes()
        changes = tuple(change for change in everything if change.path != MANIFEST_PATH)
        result = Result(
            changes=changes,
            diff=unified_diff(changes),
            dry_run=dry_run,
            warnings=(*warnings, *self.warnings, *stale_warning(stale)),
            kept=tuple(self.kept),
            skipped=tuple(self.skipped),
            manifest_updated=len(everything) != len(changes),
            recorded=self.adopted,
        )
        return result, stale


def _is_stale(record: FileRecord | EditRecord, manifest: Manifest) -> bool:
    """Whether no run makes ``record``'s file or edit in the end."""
    if isinstance(record, FileRecord):
        file = manifest.files.get(record.path)
        return file is not None and file.stale
    return record in manifest.edits


def _unfinished(item: _Repetition, workspace: Workspace, batch: Batch) -> bool:
    """Whether ``item`` should be repeated once more, now that the others have been."""
    if item.changed:
        return False
    run = item.key or item.recorded
    if any(
        edit.run == run
        and not edit.stale
        and not edit.removed
        and batch.rewritten_since(item.recorded, edit.path)
        for edit in _manifest(workspace).edits
    ):
        return True
    if not item.yielded:
        return False
    regen = Regeneration(
        workspace, Setup(run), on_hand_edit="stop", restore=False, registry=default_registry
    )
    return any(regen.is_open(yielded) for yielded in item.yielded)


def _in_order(items: Sequence[_Repetition], manifest: Manifest) -> list[_Repetition]:
    """The order to repeat ``items`` in: a run that creates a file before those that edit it.

    Otherwise it's the manifest's order. If runs wait for each other, since each edits a file
    that another one creates, the first of them in the manifest's order goes first.
    """
    creators: dict[RunKey, set[RunKey]] = {}
    for edit in manifest.edits:
        file = manifest.files.get(edit.path)
        if file is not None and not file.stale and not edit.stale and edit.run not in file.runs:
            creators.setdefault(edit.run, set()).update(file.runs)
    remaining = list(items)
    ordered = []
    while remaining:
        waiting = {item.recorded for item in remaining}
        ready = (i for i in remaining if waiting.isdisjoint(creators.get(i.recorded, ())))
        item = next(ready, remaining[0])
        remaining.remove(item)
        ordered.append(item)
    return ordered


# --- the runs and their options ------------------------------------------------------------


def _prepare(
    runs: Sequence[RunKey], generators: _Generators, changes: Mapping[str, object]
) -> tuple[list[_Repetition], list[_Problem]]:
    """Find the runs' generators and options; ``changes`` are for the only run, if there are any."""
    items: list[_Repetition] = []
    problems: list[_Problem] = []
    setups: dict[tuple[str, tuple[object, ...]], list[_Repetition]] = {}
    for run in runs:
        try:
            found = generators.get(run.generator)
        except GeneratorError as exc:
            problems.append(generators.missing(run, exc))
            continue
        specs = {spec.name: spec for spec in option_specs(found.generator.options)}
        options = {
            name: _typed(specs[name], value) if name in specs else value
            for name, value in run.options
        }
        item = _Repetition(run, {**options, **changes}, found, changed=bool(changes))
        setup = _setup(found.generator, run)
        if setup is None:
            items.append(item)
        else:
            setups.setdefault((run.generator, setup), []).append(item)
    for same in setups.values():
        if len(same) == 1:
            items += same
        else:
            problems.append(_recorded_twice(same))
    return items, problems


def _setup(generator: Generator[Any], run: RunKey) -> tuple[object, ...] | None:
    """The values of the options in ``identity``, which say which setup ``run`` is."""
    if generator.identity is None:
        return None
    values = _values(generator, run)
    return tuple(values.get(name) for name in generator.identity)


def _values(generator: Generator[Any], run: RunKey) -> dict[str, OptionValue]:
    """The run's options, those with a default included, as they'd be recorded."""
    defaults = {
        spec.name: spec.default for spec in option_specs(generator.options) if not spec.required
    }
    return dict(RunKey.create(run.generator, defaults).options) | dict(run.options)


def _typed(spec: OptionSpec, value: OptionValue) -> object:
    """A recorded value as the option's type, or as it is if it isn't valid any more."""
    if isinstance(value, tuple):
        return list(value)
    if spec.kind == "path" and isinstance(value, str):
        return spec.type(value)
    if spec.kind == "enum":
        for member in spec.type:
            if RunKey.create("run", {spec.name: member}).options == ((spec.name, value),):
                return member
    return value


def _recorded_twice(items: Sequence[_Repetition]) -> _Problem:
    runs = tuple(item.recorded for item in items)
    generator = items[0].found.generator
    name = generator.name
    if generator.identity:
        same = " and ".join("--" + option.replace("_", "-") for option in generator.identity)
        what = f"these runs are one setup of {name!r}, as {same} is the same"
        if len(generator.identity) > 1:
            what = f"these runs are one setup of {name!r}, as {same} are the same"
    else:
        what = f"{name!r} has one setup per project, but {len(runs)} runs of it are recorded"
    both = "both" if len(runs) == 2 else "them all"
    return _Problem(
        runs,
        JoinwrightError(f"{what}, from before the generator said so."),
        f"Run it once with the options you want now, and that replaces {both}:\n"
        f"joinwright run {name} …",
    )


def _choose(
    generator: Generator[Any], runs: Sequence[RunKey], given: Mapping[str, object]
) -> tuple[list[RunKey], dict[str, object]]:
    """Choose the run that flags on the command line are about.

    Returns:
        The run, and the given options if they change it. Several runs are returned only if
        they're recorded for one setup, which is a problem of its own.

    Raises:
        OptionsError: if the flags don't choose one run.
    """
    name = generator.name
    flags = RunKey.create(name, given)
    chosen = [flag.flag for flag in option_specs(generator.options) if flag.name in given]

    def changes(run: RunKey) -> dict[str, object]:
        values = _values(generator, run)
        same = all(values.get(option) == value for option, value in flags.options)
        return {} if same else dict(given)

    if generator.identity is None:
        exact = [run for run in runs if _values(generator, run) == _values(generator, flags)]
        if len(exact) == 1:
            return exact, {}
        if len(runs) == 1:
            return list(runs), changes(runs[0])
        raise OptionsError(
            f"generator {name!r} has {len(runs)} recorded runs, and doesn't say which options"
            " make a separate setup, so joinwright can't tell which one to change:\n"
            f"{_listed(runs)}\n"
            "Add identity= to its @generator. If you can't, run it with all the options you want,"
            " then drop the old run with 'joinwright forget'."
        )
    wanted = {option: value for option, value in flags.options if option in generator.identity}
    matching = [
        run
        for run in runs
        if all(_values(generator, run).get(option) == wanted[option] for option in wanted)
    ]
    if not matching:
        raise OptionsError(
            f"no recorded run of {name} has {RunKey(name, tuple(wanted.items())).flags()}."
            f" Its runs:\n{_listed(runs)}\n"
            f"For a new one, use 'joinwright run {name}'."
        )
    if len({_setup(generator, run) for run in matching}) > 1:
        missing = [
            "--" + option.replace("_", "-") for option in generator.identity if option not in given
        ]
        raise OptionsError(
            f"generator {name!r} has {len(matching)} recorded runs, and {' '.join(chosen)} could be"
            f" for any of them. Add {' and '.join(missing)} to say which:\n{_listed(matching)}"
        )
    return matching, changes(matching[0])


def _listed(runs: Collection[RunKey]) -> str:
    return "\n".join(f"  {run.describe()}" for run in runs)


# --- problems ------------------------------------------------------------------------------


def _outdated(item: _Repetition) -> tuple[list[OptionSpec], set[str]]:
    """Why a run's recorded options don't suit its generator any more.

    Returns:
        The required options without a value, and the names of the options that are gone or
        whose value isn't valid.
    """
    specs = {spec.name: spec for spec in option_specs(item.found.generator.options)}
    missing = [spec for spec in specs.values() if spec.required and spec.name not in item.options]
    wrong = {
        name
        for name, value in item.options.items()
        if name not in specs or not matches(specs[name], value)
    }
    return missing, wrong


def _failed(item: _Repetition, error: JoinwrightError, runs: Sequence[RunKey]) -> _Problem:
    """The problem of a run that was tried."""
    if not isinstance(error, OptionsError):
        return _Problem((item.recorded,), error, error.hint)
    generator = item.found.generator
    name, identity = generator.name, generator.identity
    missing, wrong = _outdated(item)
    needed = {spec.name for spec in missing}
    alone = [run.generator for run in runs].count(name) == 1
    # regenerate's flags can add the options, if they can choose the run.
    if missing and not wrong and (alone if identity is None else needed.isdisjoint(identity)):
        chosen = tuple(option for option in item.recorded.options if option[0] in (identity or ()))
        flags = [RunKey(name, chosen).describe(), *(f"{spec.flag} …" for spec in missing)]
        what = "it" if len(missing) == 1 else "them"
        return _Problem(
            (item.recorded,), error, f"Add {what}: joinwright regenerate {' '.join(flags)}"
        )
    hint = f"Run it once with the options you want now:\njoinwright run {name} …"
    known = identity is not None and all(
        option in item.options or not (missing or wrong) for option in identity
    )
    if known and wrong.isdisjoint(identity or ()):
        hint = hint.replace(" now:", " now, and that replaces it:")
    else:
        hint += (
            "\nThen drop the old run, without changing its files:\n"
            f"joinwright forget {item.recorded.describe()}"
        )
    return _Problem((item.recorded,), error, hint)


def _error(problems: Sequence[_Problem], runs: Sequence[RunKey]) -> JoinwrightError:
    """One error for all the ``runs`` that can't be repeated."""
    failed = [run for problem in problems for run in problem.runs]
    if len(runs) == 1:
        summary = "the recorded run can't be repeated:"
    else:
        summary = f"{len(failed)} of {len(runs)} recorded runs can't be repeated:"
    order = sorted(problems, key=lambda problem: problem.runs[0].describe())
    message = "\n\n".join([summary, *(problem.text() for problem in order), "Nothing was written."])
    fine = {run.generator for run in runs} - {run.generator for run in failed}
    hint = None
    if fine:
        commands = " and ".join(f"'joinwright regenerate {name}'" for name in sorted(fine))
        hint = f"To repeat only the runs of other generators, use {commands}."
    conflicts = all(isinstance(problem.error, ConflictError) for problem in problems)
    error = (ConflictError if conflicts else JoinwrightError)(message, hint=hint)
    error.__cause__ = ExceptionGroup("the runs' errors", [problem.error for problem in order])
    return error


# --- forgetting ----------------------------------------------------------------------------


def find_runs(
    workspace: Workspace, generator: str, flags: Sequence[str] | None
) -> tuple[RunKey, ...]:
    """The recorded runs that ``joinwright forget`` is about.

    Args:
        workspace: The project.
        generator: The generator's name. It needn't be installed.
        flags: The run's options, as :meth:`RunKey.flags` writes them, split into words.
            ``None`` for every run of the generator.

    Raises:
        OptionsError: if there's no such run.
    """
    recorded = recorded_runs(_manifest(workspace))
    own = [run for run in recorded if run.generator == generator]
    if not own:
        message = f"no runs of {generator!r} are recorded in {MANIFEST_PATH}."
        if recorded:
            names = ", ".join(dict.fromkeys(run.generator for run in recorded))
            message += f" It has runs of: {names}."
        raise OptionsError(message)
    if flags is None:
        runs = tuple(own)
    else:
        wanted = _words(flags)
        runs = tuple(run for run in own if _words(shlex.split(run.flags())) == wanted)
    if not runs:
        given = shlex.join([generator, *(flags or ())])
        raise OptionsError(
            f"no recorded run is '{given}'. The runs of {generator}:\n{_listed(own)}",
            hint=f"To drop all of them: joinwright forget --all {generator}",
        )
    return runs


def forget(workspace: Workspace, runs: Collection[RunKey]) -> Forgotten:
    """Drop recorded ``runs`` from the manifest, without changing any other file."""
    manifest = _manifest(workspace)
    files: dict[str, FileRecord] = {}
    shared = 0
    for path, record in manifest.files.items():
        others = tuple(run for run in record.runs if run not in runs)
        if others:
            files[path] = replace(record, runs=others)
            shared += others != record.runs
    edits = tuple(edit for edit in manifest.edits if edit.run not in runs)
    workspace.write(MANIFEST_PATH, dumps(Manifest(files, edits)))
    workspace.commit()
    return Forgotten(
        tuple(runs), len(manifest.files) - len(files), len(manifest.edits) - len(edits), shared
    )


def _words(flags: Sequence[str]) -> list[str]:
    """``flags`` with ``--name=value`` as two words."""
    words: list[str] = []
    for flag in flags:
        name, equals, value = flag.partition("=")
        words += [name, value] if equals and flag.startswith("--") else [flag]
    return words
