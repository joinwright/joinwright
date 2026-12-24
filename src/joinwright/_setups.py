"""Which recorded runs a run replaces: the same setup of a generator, with other options.

A generator says with ``identity`` which options make a separate setup (ADR-0030):
``route --name users`` and ``route --name invoices`` are two, ``demo`` and ``demo --strict``
are one whose option changed.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from joinwright._manifest import OptionValue, RunKey
from joinwright._options import option_specs

__all__ = ["Setup"]


@dataclass(frozen=True)
class Setup:
    """A run, and what's needed to recognize earlier runs of the same setup.

    Args:
        run: The run's key.
        identity: The options that make a separate setup, or ``None`` if the generator
            doesn't say, so that every run is one of its own.
        defaults: The default of each option that has one, as recorded.
        known: The names of the generator's options.
        given: The names of the options the run was given.
        replacing: A recorded run that this one replaces, whatever its options are.
    """

    run: RunKey
    identity: tuple[str, ...] | None = None
    defaults: Mapping[str, OptionValue] = field(default_factory=dict)
    known: frozenset[str] = frozenset()
    given: frozenset[str] = frozenset()
    replacing: RunKey | None = None

    @classmethod
    def of(
        cls,
        run: RunKey,
        options_class: type[Any],
        identity: tuple[str, ...] | None,
        given: Collection[str] | None,
        replacing: RunKey | None = None,
    ) -> "Setup":
        """Make the setup of ``run``. ``given`` is ``None`` if that isn't known, e.g. for an
        instance of the options class; then no option counts as left out."""
        specs = option_specs(options_class)
        known = frozenset(spec.name for spec in specs)
        defaults = {spec.name: spec.default for spec in specs if not spec.required}
        recorded = dict(RunKey.create(run.generator, defaults).options)
        names = known if given is None else frozenset(given)
        return cls(run, identity, recorded, known, names, replacing)

    def replaces(self, other: RunKey) -> bool:
        """Whether ``other`` is an earlier run of the same setup, with other options."""
        if other != self.run and other == self.replacing:
            return True
        if self.identity is None or other == self.run or other.generator != self.run.generator:
            return False
        return all(
            self._value(other, name) == self._value(self.run, name) for name in self.identity
        )

    def left_out(self, replaced: Iterable[RunKey]) -> list[tuple[RunKey, str]]:
        """The options set in the ``replaced`` runs that this one doesn't mention.

        Returns:
            ``(run, flag)`` pairs, e.g. ``--strict`` or ``--level 3``. An option whose value is
            the same anyway, or that the generator no longer has, isn't one of them.
        """
        return [
            (other, RunKey(other.generator, ((name, value),)).flags())
            for other in replaced
            for name, value in other.options
            if name in self.known - self.given and value != self._value(self.run, name)
        ]

    def _value(self, run: RunKey, name: str) -> OptionValue | None:
        return dict(run.options).get(name, self.defaults.get(name))
