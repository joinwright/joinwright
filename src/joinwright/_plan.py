"""Plans and the base operation type."""

from collections.abc import Sequence
from dataclasses import dataclass, field

from joinwright._render import Templates
from joinwright.errors import PlanError

__all__ = ["Operation", "Plan"]


class Operation:
    """Base class for operations: declarative changes to one file in the project.

    Concrete operations are frozen dataclasses that hold data only. The engine and the edit
    backends implement them. Every operation is idempotent: applying it to its own output
    changes nothing.
    """

    __slots__ = ()

    path: str
    """The file the operation changes, relative to the project root (POSIX style)."""


@dataclass(frozen=True)
class Plan:
    """An ordered list of operations for the engine to apply.

    Args:
        ops: The operations, applied in order. Later operations see the results of earlier
            ones. Stored as a tuple.
        templates: Where ``Render`` operations find their templates. Required if the plan
            contains a ``Render`` operation.
    """

    ops: Sequence[Operation]
    templates: Templates | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        ops = tuple(self.ops)
        for index, op in enumerate(ops):
            if not isinstance(op, Operation):
                nested = isinstance(op, list | tuple | Plan)
                raise PlanError(
                    f"plan item {index} is not an operation: {op!r}"
                    " (expected e.g. ops.CreateFile or ops.Render)",
                    hint=(
                        "To add the operations of another list, put a * before it:"
                        " [ops.CreateFile(...), *more]."
                        if nested
                        else None
                    ),
                )
        object.__setattr__(self, "ops", ops)
