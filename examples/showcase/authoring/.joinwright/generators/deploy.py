"""The deploy generator. Run it with: joinwright run deploy"""

from dataclasses import dataclass, field
from enum import Enum

from joinwright import Context, Plan, generator, ops


class Runner(Enum):
    LINUX = "ubuntu-latest"
    MAC = "macos-latest"


@dataclass
class Options:
    service: str = field(metadata={"help": "The service to deploy, e.g. billing."})
    runner: Runner = field(default=Runner.LINUX, metadata={"help": "Where the job runs."})
    timeout_minutes: int = field(default=10, metadata={"help": "When to give up."})
    notify: bool = field(default=True, metadata={"help": "Post the result to the team's chat."})
    region: list[str] = field(default_factory=list, metadata={"help": "Repeat for each region."})
    environment: str | None = field(default=None, metadata={"help": "A GitHub environment."})

    def __post_init__(self) -> None:
        if not 1 <= self.timeout_minutes <= 60:
            raise ValueError("--timeout-minutes must be from 1 to 60")


@generator("deploy", options=Options)
def generate(opts: Options, ctx: Context) -> Plan:
    """Add a workflow that deploys a service."""
    path = f".github/workflows/deploy-{opts.service}.yml"
    return Plan([ops.Render("deploy.yml.j2", path, opts=opts)])
