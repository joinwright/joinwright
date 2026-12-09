"""Generators for the Acme API's tooling."""

from joinwright import Context, NoOptions, Plan, generator, ops


@generator("testing")
def testing(opts: NoOptions, ctx: Context) -> Plan:
    """Set the project up for pytest."""
    return Plan(
        [
            ops.AppendToArray("pyproject.toml", "dependency-groups.dev", "pytest>=8"),
            ops.SetKey("pyproject.toml", "tool.pytest.ini_options.testpaths", ["tests"]),
            ops.SetKey("pyproject.toml", "tool.ruff.line-length", 100),
        ]
    )
