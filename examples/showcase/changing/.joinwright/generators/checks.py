"""The checks generator. Run it with: joinwright run checks"""

from dataclasses import dataclass, field

from joinwright import Context, Plan, generator, ops


@dataclass
class Options:
    strict: bool = field(default=False, metadata={"help": "Check every function's types."})
    line_length: int = field(default=88, metadata={"help": "The longest line ruff allows."})


# One setup per project, so a run with other options changes what the last one made.
@generator("checks", options=Options, identity=())
def generate(opts: Options, ctx: Context) -> Plan:
    """Set up the project's checks."""
    plan = [
        ops.CreateFile("check.sh", "ruff check .\nmypy .\n"),
        ops.SetKey("pyproject.toml", "tool.ruff.line-length", opts.line_length),
        ops.SetKey("pyproject.toml", "tool.mypy.strict", opts.strict),
    ]
    if opts.strict:
        plan.append(ops.CreateFile("TYPES.md", "Every function needs type hints.\n"))
    return Plan(plan)
