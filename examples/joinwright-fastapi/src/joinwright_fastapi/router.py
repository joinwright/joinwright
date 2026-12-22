"""The ``fastapi-router`` generator."""

import re
import tomllib
from dataclasses import dataclass, field

from joinwright import Context, Plan, generator, ops
from joinwright.anchors import Module  # "the whole file", for InsertInto

FASTAPI = "fastapi>=0.115"
"""The requirement added to projects that don't depend on fastapi yet."""


@dataclass
class RouterOptions:
    name: str = field(metadata={"help": "The router module, e.g. invoices."})


@generator("fastapi-router", options=RouterOptions)
def router(opts: RouterOptions, ctx: Context) -> Plan:
    """Add a FastAPI router and its test."""
    name = opts.name
    plan = [
        ops.Render("router.py.j2", f"app/routers/{name}.py", name=name),
        ops.Render("router_test.py.j2", f"tests/test_{name}.py", name=name),
        ops.AddImport("app/main.py", "app.routers", [name]),
        ops.InsertInto("app/main.py", Module(), f"app.include_router({name}.router)"),
    ]
    if not _has_other_fastapi(ctx):
        plan.append(ops.AppendToArray("pyproject.toml", "project.dependencies", FASTAPI))
    return Plan(plan)


def _has_other_fastapi(ctx: Context) -> bool:
    """Whether the project depends on fastapi with a requirement other than ``FASTAPI``.

    ``FASTAPI`` itself doesn't count: an earlier run may have added it, and leaving the op
    out of the plan then would warn that it's no longer generated.
    """
    project = tomllib.loads(ctx.read("pyproject.toml") or "").get("project", {})
    others = [dep for dep in project.get("dependencies", []) if dep != FASTAPI]
    # The name is what comes before any extras, version or marker: "fastapi[standard]>=1".
    names = [re.match(r"[\w.-]*", dep.strip()) for dep in others]
    return any(name is not None and name[0].lower() == "fastapi" for name in names)
