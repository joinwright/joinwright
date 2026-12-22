"""The ``fastapi-router`` generator."""

import keyword
import re
from dataclasses import dataclass, field

from joinwright import Context, Plan, generator, ops
from joinwright.anchors import Module  # "the whole file", for InsertInto


@dataclass
class RouterOptions:
    name: str = field(metadata={"help": "The router module, e.g. invoices."})

    def __post_init__(self) -> None:
        # app/main.py imports the module by this name, where "app" is the FastAPI app.
        valid = re.fullmatch(r"[a-z][a-z0-9_]*", self.name) and not keyword.iskeyword(self.name)
        if not valid or self.name == "app":
            raise ValueError(
                f"--name {self.name!r} can't be a router's name: use a lowercase Python name"
                " other than 'app', e.g. invoices or line_items"
            )


@generator("fastapi-router", options=RouterOptions)
def router(opts: RouterOptions, ctx: Context) -> Plan:
    """Add a FastAPI router and its test."""
    name = opts.name
    return Plan(
        [
            ops.Render("router.py.j2", f"app/routers/{name}.py", name=name),
            ops.Render("router_test.py.j2", f"tests/test_{name}.py", name=name),
            ops.AddImport("app/main.py", "app.routers", [name]),
            ops.InsertInto("app/main.py", Module(), f"app.include_router({name}.router)"),
            ops.AddDependency("pyproject.toml", "fastapi>=0.115"),
        ]
    )
