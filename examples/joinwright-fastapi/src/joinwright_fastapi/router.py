"""The ``fastapi-router`` generator."""

from dataclasses import dataclass, field

from joinwright import Context, Plan, generator, ops
from joinwright.anchors import Module  # "the whole file", for InsertInto


@dataclass
class RouterOptions:
    name: str = field(metadata={"help": "The router module, e.g. invoices."})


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
