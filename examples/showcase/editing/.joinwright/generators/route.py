"""The route generator. Run it with: joinwright run route"""

from dataclasses import dataclass, field

from joinwright import Context, Plan, generator, ops
from joinwright.anchors import Module, Variable


@dataclass
class Options:
    name: str = field(metadata={"help": "The route module, e.g. invoices."})


@generator("route", options=Options, identity=("name",))
def generate(opts: Options, ctx: Context) -> Plan:
    """Add a route module, register it in app/main.py and smoke-test it."""
    name = opts.name
    return Plan(
        [
            ops.Render("route.py.j2", f"app/routes/{name}.py", name=name),
            ops.AddImport("app/main.py", "app.routes", [name]),
            ops.InsertInto("app/main.py", Module(), f"app.include_router({name}.router)"),
            ops.AppendToList("tests/test_smoke.py", Variable("ROUTES"), f'"/{name}/"'),
        ]
    )
