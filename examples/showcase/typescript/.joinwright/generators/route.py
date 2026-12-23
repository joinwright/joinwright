"""The route generator. Run it with: joinwright run route"""

from dataclasses import dataclass, field

from joinwright import Context, Plan, generator, ops
from joinwright.anchors import Function, Statement, Variable


@dataclass
class Options:
    name: str = field(metadata={"help": "The route module, e.g. invoices."})


@generator("route", options=Options)
def generate(opts: Options, ctx: Context) -> Plan:
    """Add a route module, use it in src/app.ts and link to it in src/nav.ts."""
    name = opts.name
    return Plan(
        [
            ops.Render("route.ts.j2", f"src/routes/{name}.ts", name=name),
            ops.AddImport("src/app.ts", f"./routes/{name}", [name]),
            ops.InsertInto(
                "src/app.ts",
                Statement("return app", within=Function("createApp")),
                f'app.use("/{name}", {name});',
                position="before",
            ),
            ops.AppendToList(
                "src/nav.ts",
                Variable("nav"),
                f'{{ path: "/{name}", label: "{name.capitalize()}" }}',
            ),
        ]
    )
