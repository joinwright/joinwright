"""A generator whose output is only a starting point."""

from dataclasses import dataclass, field

from joinwright import Context, Plan, generator, ops


@dataclass
class Options:
    date: str = field(metadata={"help": "When it happened, e.g. 2026-12-23."})
    title: str = field(metadata={"help": "What happened, in a few words."})


@generator("postmortem", options=Options)
def generate(opts: Options, ctx: Context) -> Plan:
    """Start the write-up of an incident."""
    path = f"docs/postmortems/{opts.date}.md"
    return Plan(
        [
            ops.CreateOnce(ops.Render("postmortem.md.j2", path, date=opts.date, title=opts.title)),
        ]
    )
