"""Documentation generators for this project."""

import tomllib
from dataclasses import dataclass, field

from joinwright import Context, Plan, generator, ops


@dataclass
class ChangelogOptions:
    version: str | None = field(
        default=None, metadata={"help": "First version; defaults to pyproject.toml's."}
    )


@generator("changelog", options=ChangelogOptions)
def changelog(opts: ChangelogOptions, ctx: Context) -> Plan:
    """Add a CHANGELOG.md in Keep a Changelog format."""
    project = tomllib.loads(ctx.read("pyproject.toml") or "").get("project", {})
    return Plan(
        [
            ops.Render(
                "changelog.md.j2",
                "CHANGELOG.md",
                name=project.get("name", ctx.project.name),
                version=opts.version or project.get("version", "0.1.0"),
            )
        ]
    )
