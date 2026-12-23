"""Anchors: where in a file an edit applies (ADR-0015).

Anchors are data, like operations. They name structural places most programming
languages have (the module, a class, a function, a variable, a statement), and each edit
backend decides what they mean in its language and documents it. The Python backend's
meanings are in :mod:`joinwright.backends._python_code`, and the TypeScript backend's in
:mod:`joinwright.backends._typescript_code`. A backend that doesn't support an
anchor doesn't support the operation using it.

Definitions are looked up in the body of the module, or of the class or function given as
``within``, not inside ``if`` or ``try`` blocks there::

    Class("Settings")                     # class Settings, at module level
    Class("Settings").function("load")    # its method load
    Function("create_app")                # def create_app(), at module level
    Variable("ROUTERS")                   # ROUTERS = [...]
    Statement("app = FastAPI()")          # compared by meaning, not text
    Statement("app = FastAPI()", within=Function("create_app"))
"""

from dataclasses import dataclass, field

from joinwright.errors import PlanError

__all__ = ["Anchor", "Class", "Function", "Module", "Statement", "Variable"]


class Anchor:
    """Base class for anchors. Concrete anchors are frozen dataclasses."""

    __slots__ = ()

    def describe(self) -> str:
        """The anchor in running text, e.g. ``"function 'load' in class 'Settings'"``."""
        raise NotImplementedError  # pragma: no cover - every concrete anchor overrides it


def _check_name(kind: str, name: object) -> None:
    if not isinstance(name, str) or not name or any(char.isspace() for char in name):
        raise PlanError(f"{kind}: name must be a non-empty str without spaces, not {name!r}")


def _check_within(kind: str, within: object) -> None:
    if within is not None and not isinstance(within, (Class, Function)):
        raise PlanError(f"{kind}: within must be a Class, a Function or None, not {within!r}")


def _in(within: "Class | Function | None") -> str:
    return "" if within is None else f" in {within.describe()}"


@dataclass(frozen=True)
class Module(Anchor):
    """The whole file."""

    def describe(self) -> str:
        """``"the module"``."""
        return "the module"


@dataclass(frozen=True)
class Class(Anchor):
    """A class definition, in the module or in ``within``.

    Args:
        name: The class's name.
        within: The class or function it's defined in; ``None`` for the module.
    """

    name: str
    within: "Class | Function | None" = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        _check_name("Class", self.name)
        _check_within("Class", self.within)

    def function(self, name: str) -> "Function":
        """A method of this class."""
        return Function(name, within=self)

    def variable(self, name: str) -> "Variable":
        """A class attribute assigned in this class's body."""
        return Variable(name, within=self)

    def nested_class(self, name: str) -> "Class":
        """A class defined in this class's body."""
        return Class(name, within=self)

    def describe(self) -> str:
        """E.g. ``"class 'Settings'"``."""
        return f"class {self.name!r}{_in(self.within)}"


@dataclass(frozen=True)
class Function(Anchor):
    """A function (or method) definition, in the module or in ``within``.

    In Python, ``async def`` and decorated functions count; in TypeScript, so do variables that
    hold a function (``const f = () => { ... }``).

    Args:
        name: The function's name.
        within: The class or function it's defined in; ``None`` for the module.
    """

    name: str
    within: "Class | Function | None" = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        _check_name("Function", self.name)
        _check_within("Function", self.within)

    def describe(self) -> str:
        """E.g. ``"function 'load' in class 'Settings'"``."""
        return f"function {self.name!r}{_in(self.within)}"


@dataclass(frozen=True)
class Variable(Anchor):
    """An assignment to a name, in the module or in ``within``.

    Args:
        name: The variable's name.
        within: The class or function it's assigned in; ``None`` for the module.
    """

    name: str
    within: "Class | Function | None" = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        _check_name("Variable", self.name)
        _check_within("Variable", self.within)

    def describe(self) -> str:
        """E.g. ``"variable 'ROUTERS'"``."""
        return f"variable {self.name!r}{_in(self.within)}"


@dataclass(frozen=True)
class Statement(Anchor):
    """A statement, in the module or in ``within``, given as code in the file's language.

    It's compared by meaning, so formatting and comments don't matter: in Python,
    ``Statement("x = {'a': 1}")`` matches ``x = {"a": 1}  # defaults``.

    Args:
        code: One statement.
        within: The class or function whose body it's in; ``None`` for the module.
    """

    code: str
    within: "Class | Function | None" = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        if not isinstance(self.code, str) or not self.code.strip():
            raise PlanError(f"Statement: code must be a non-empty str, not {self.code!r}")
        _check_within("Statement", self.within)

    def describe(self) -> str:
        """E.g. ``"statement 'app = FastAPI()'"``; long code is shortened."""
        first = self.code.strip().splitlines()[0]
        shown = first if len(first) <= 60 and "\n" not in self.code.strip() else first[:57] + "..."
        return f"statement {shown!r}{_in(self.within)}"
