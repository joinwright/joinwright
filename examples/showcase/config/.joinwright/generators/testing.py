"""Generators for the Acme API's tooling."""

from joinwright import Context, NoOptions, Plan, generator, ops


@generator("testing")
def testing(opts: NoOptions, ctx: Context) -> Plan:
    """Set the project up for pytest and vitest, and run both in CI."""
    workflow = ".github/workflows/ci.yml"
    return Plan(
        [
            ops.AppendToArray("pyproject.toml", "dependency-groups.dev", "pytest>=8"),
            ops.SetKey("pyproject.toml", "tool.pytest.ini_options.testpaths", ["tests"]),
            ops.SetKey("pyproject.toml", "tool.ruff.line-length", 100),
            ops.SetKey("package.json", "scripts.test", "vitest run"),
            ops.SetKey("package.json", "devDependencies.vitest", "^3.2.0"),
            ops.AppendToArray(workflow, "jobs.test.steps", {"run": "uv run pytest"}),
            ops.AppendToArray(workflow, "jobs.test.steps", {"run": "npm test"}),
        ]
    )
