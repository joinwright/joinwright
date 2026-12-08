"""Generators for the Acme API."""

from dataclasses import dataclass, field

from joinwright import Context, Plan, generator, ops


@dataclass
class RouteOptions:
    name: str = field(metadata={"help": "The route module, e.g. invoices."})


@generator("route", options=RouteOptions)
def route(opts: RouteOptions, ctx: Context) -> Plan:
    """Add a route module and import it in app/main.py."""
    return Plan(
        [
            ops.Render("route.py.j2", f"app/routes/{opts.name}.py", name=opts.name),
            ops.AddImport("app/main.py", "app.routes", [opts.name]),
        ]
    )
