"""Operations that edit source code at an anchor (ADR-0015).

These operations aren't tied to one language: the edit backend for the file's type
applies them, and decides what each anchor means (see :mod:`joinwright.anchors`). Code
and values are written in the file's language.
"""

from dataclasses import dataclass, field
from typing import Literal, get_args

from joinwright._paths import validate_path
from joinwright._plan import Operation
from joinwright.anchors import Anchor, Class, Function, Module, Variable
from joinwright.errors import PlanError

__all__ = ["AppendToList", "InsertInto", "Position"]

type Position = Literal["start", "end", "before", "after"]
"""Where :class:`InsertInto` puts code relative to its anchor."""

_BODIES = (Module, Class, Function)


def _check_code(op: str, path: str, what: str, code: object) -> None:
    if not isinstance(code, str) or not code.strip():
        raise PlanError(f"{op} {path!r}: {what} must be a non-empty str, not {code!r}")


def _anchor_hint(anchor: object, examples: str) -> str:
    if isinstance(anchor, type) and issubclass(anchor, Anchor):
        return f"Create one from the class, e.g. {examples}."
    return f"Use one from joinwright.anchors, e.g. {examples}."


@dataclass(frozen=True)
class InsertInto(Operation):
    """Insert code at an anchor, unless it's already there.

    ::

        ops.InsertInto("app/main.py", Module(), "app.include_router(invoices.router)")
        ops.InsertInto("app/models.py", Class("User"), "def name(self) -> str: ...")
        ops.InsertInto(
            "app/main.py",
            Statement("app = FastAPI()"),
            "app.add_middleware(Timing)",
            position="after",
        )

    The code is already there if the same statements, compared by meaning, appear in a
    row in the body it would go into, anywhere in it. If the code defines a function or
    class (in TypeScript, anything) whose name that body already defines, it's a
    :class:`~joinwright.errors.ConflictError` rather than a second definition, unless
    ``replace`` is true.

    Args:
        path: The file, relative to the project root.
        anchor: Where the code goes.
        code: One or more statements in the file's language. Indentation is adjusted to
            where it goes.
        position: ``"start"`` or ``"end"`` of the body of a :class:`~joinwright.anchors.Module`,
            :class:`~joinwright.anchors.Class` or :class:`~joinwright.anchors.Function`
            anchor; or ``"before"`` or ``"after"`` any anchor but ``Module``.
        replace: If the code is one function or class definition (in TypeScript, one
            declaration of any kind) and the body already
            defines that name differently, replace the existing definition where it is.
            The engine uses this to update a definition it inserted (ADR-0017).
    """

    path: str
    anchor: Anchor
    code: str
    position: Position = field(default="end", kw_only=True)
    replace: bool = field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", validate_path(self.path))
        if not isinstance(self.anchor, Anchor):
            raise PlanError(
                f"InsertInto {self.path!r}: anchor must be an Anchor, not {self.anchor!r}",
                hint=_anchor_hint(self.anchor, 'Module() or Function("main")'),
            )
        _check_code("InsertInto", self.path, "code", self.code)
        if self.position not in get_args(Position.__value__):
            raise PlanError(
                f"InsertInto {self.path!r}: position must be 'start', 'end', 'before' or"
                f" 'after', not {self.position!r}"
            )
        if self.position in ("start", "end") and not isinstance(self.anchor, _BODIES):
            raise PlanError(
                f"InsertInto {self.path!r}: position {self.position!r} needs a Module, Class or"
                f" Function anchor, whose body the code goes into; use 'before' or 'after'"
                f" with {type(self.anchor).__name__}"
            )
        if self.position in ("before", "after") and isinstance(self.anchor, Module):
            raise PlanError(
                f"InsertInto {self.path!r}: there's nothing {self.position} the module;"
                " use position 'start' or 'end'"
            )


@dataclass(frozen=True)
class AppendToList(Operation):
    """Append a value to a list or tuple assigned to a variable, unless it's already there.

    ::

        ops.AppendToList("app/main.py", Variable("ROUTERS"), "invoices.router")

    In TypeScript, the variable holds an array. The value is already there if an element
    means the same (in Python, ``'a'`` and ``"a"`` are the same). The list's layout is kept:
    one line, or one element per line.

    Args:
        path: The file, relative to the project root.
        anchor: The variable whose value is a list or tuple literal.
        value: An expression in the file's language.
    """

    path: str
    anchor: Variable
    value: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", validate_path(self.path))
        if not isinstance(self.anchor, Variable):
            raise PlanError(
                f"AppendToList {self.path!r}: anchor must be a Variable, not {self.anchor!r}",
                hint=_anchor_hint(self.anchor, 'Variable("ROUTERS")'),
            )
        _check_code("AppendToList", self.path, "value", self.value)
