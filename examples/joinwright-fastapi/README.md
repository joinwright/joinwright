# joinwright-fastapi

An example of a joinwright generator in a package of its own, found through its entry
point like any third-party plugin. It isn't published.

`fastapi-router` adds a router to a FastAPI app:

```console
$ joinwright run fastapi-router --name invoices --dry-run
```

It adds the router to an import in `app/main.py`, at the end: joinwright doesn't sort
imports. If your project checks that they're sorted, let ruff sort what joinwright writes,
as `sample-app/pyproject.toml` does:

```toml
[tool.joinwright.format]
"*.py" = ["ruff", "check", "--select", "I", "--fix", "--quiet", "--stdin-filename", "{path}", "-"]
```

- `src/joinwright_fastapi/router.py` is the generator, with its templates in `templates/`.
- `sample-app/` is a small FastAPI app to run it on. The tests work on a copy of it.
- `tests/` runs the generator on the sample app, then the app's own tests.

From the root of the joinwright repository, `uv sync` installs it, and
`uv run pytest --no-cov examples/joinwright-fastapi` runs its tests.
