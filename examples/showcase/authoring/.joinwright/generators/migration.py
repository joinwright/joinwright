"""The migration generator. Run it with: joinwright run migration"""

from dataclasses import dataclass, field
from pathlib import PurePosixPath

from joinwright import Context, Plan, generator, ops


@dataclass
class Options:
    name: str = field(metadata={"help": "What it does, e.g. add_invoices."})


def migration_number(ctx: Context, name: str) -> str:
    last = 0
    for path in ctx.glob("migrations/[0-9][0-9][0-9][0-9]_*.sql"):
        number, _, existing = PurePosixPath(path).stem.partition("_")
        if existing == name:
            return number  # an earlier run made it
        last = int(number)  # glob returns them sorted
    return f"{last + 1:04}"


@generator("migration", options=Options)
def generate(opts: Options, ctx: Context) -> Plan:
    """Start the next database migration."""
    number = migration_number(ctx, opts.name)
    path = f"migrations/{number}_{opts.name}.sql"
    return Plan([ops.CreateOnce(ops.CreateFile(path, f"-- {opts.name}\n"))])
