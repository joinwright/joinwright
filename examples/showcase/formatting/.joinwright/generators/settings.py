"""A generator whose template output isn't formatted the way the project wants."""

from dataclasses import dataclass, field

from joinwright import Context, generator, ops


@dataclass
class SettingsOptions:
    host: list[str] = field(
        default_factory=lambda: ["localhost"],
        metadata={"help": "An allowed host; repeat for more."},
    )


@generator("settings", options=SettingsOptions)
def settings(opts: SettingsOptions, ctx: Context) -> list[ops.CreateFile]:
    """Add src/acme_api/settings.py."""
    hosts = ",".join(repr(host) for host in opts.host)
    return [ops.CreateFile("src/acme_api/settings.py", f"DEBUG=False\nALLOWED_HOSTS=[{hosts}]\n")]
