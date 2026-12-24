"""The metrics generator. Run it with: joinwright run metrics"""

from dataclasses import dataclass, field

from joinwright import Context, Plan, generator, ops
from joinwright.anchors import Module

MAIN = "app/main.py"
PUSH = """\
import httpx


def start(url: str) -> None:
    httpx.post(url)
"""


@dataclass
class Options:
    path: str = field(default="/metrics", metadata={"help": "Where the app serves them."})
    push: bool = field(default=False, metadata={"help": "Also push them to a server."})


@generator("metrics", options=Options, identity=())
def generate(opts: Options, ctx: Context) -> Plan:
    """Add metrics to the app."""
    plan = [
        ops.AddImport(MAIN, "acme_metrics", ["add_metrics"]),
        ops.InsertInto(MAIN, Module(), f'add_metrics(app, path="{opts.path}")'),
    ]
    if opts.push:
        plan += [
            ops.CreateFile("app/push.py", PUSH),
            ops.AddDependency("pyproject.toml", "httpx"),
            ops.SetKey("pyproject.toml", "tool.metrics.push", True),
            ops.AddImport(MAIN, "os"),
            ops.AddImport(MAIN, "app", ["push"]),
            ops.InsertInto(MAIN, Module(), 'push.start(os.environ["METRICS_URL"])'),
        ]
    return Plan(plan)
