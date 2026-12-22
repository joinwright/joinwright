"""Generators for the Acme API's tooling."""

from joinwright import Context, NoOptions, Plan, generator, ops


@generator("testing")
def testing(opts: NoOptions, ctx: Context) -> Plan:
    """Set the project up for pytest and vitest, run both in CI, and say how in the README."""
    workflow = ".github/workflows/ci.yml"
    return Plan(
        [
            ops.AddDependency("pyproject.toml", "pytest>=8", key="dependency-groups.dev"),
            ops.SetKey("pyproject.toml", "tool.pytest.ini_options.testpaths", ["tests"]),
            ops.SetKey("pyproject.toml", "tool.ruff.line-length", 100),
            ops.SetKey("package.json", "scripts.test", "vitest run"),
            ops.SetKey("package.json", "devDependencies.vitest", "^3.2.0"),
            ops.AppendToArray(workflow, "jobs.test.steps", {"run": "uv run pytest"}),
            ops.AppendToArray(workflow, "jobs.test.steps", {"run": "npm test"}),
            ops.ReplaceRegion(
                "README.md", "testing", "Run the tests with `uv run pytest` and `npm test`.\n"
            ),
        ]
    )
