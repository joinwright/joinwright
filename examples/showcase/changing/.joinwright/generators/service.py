"""The service generator. Run it with: joinwright run service"""

from dataclasses import dataclass, field

from joinwright import Context, Plan, generator, ops


@dataclass
class Options:
    name: str = field(metadata={"help": "The service, e.g. billing."})
    port: int = field(default=8000, metadata={"help": "The port it listens on."})


# Each name is a setup of its own. They share one value: the service that starts by default.
@generator("service", options=Options, identity=("name",))
def generate(opts: Options, ctx: Context) -> Plan:
    """Add a service."""
    return Plan(
        [
            ops.CreateFile(f"services/{opts.name}.env", f"PORT={opts.port}\n"),
            ops.SetKey("pyproject.toml", "tool.services.default", opts.name),
        ]
    )
