"""The ``fastapi-router`` generator."""

from dataclasses import dataclass, field

from joinwright import Context, Plan, generator


@dataclass
class RouterOptions:
    name: str = field(metadata={"help": "The router module, e.g. invoices."})


@generator("fastapi-router", options=RouterOptions)
def router(opts: RouterOptions, ctx: Context) -> Plan:
    """Add a FastAPI router and its test."""
    # To be written by the maintainer (Phase 6); tests/test_router.py says what it does.
    raise NotImplementedError("the fastapi-router generator isn't written yet")
