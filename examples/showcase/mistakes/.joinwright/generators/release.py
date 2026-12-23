"""Generators with deliberate bugs, to show joinwright's error messages."""

from joinwright import Context, NoOptions, Operation, generator, ops
from joinwright.anchors import Module, Variable


@generator("release-notes")
def release_notes(opts: NoOptions, ctx: Context) -> list[ops.Render]:
    """Add RELEASE_NOTES.md (its template uses a variable it isn't given)."""
    return [ops.Render("release-notes.md.j2", "RELEASE_NOTES.md", version="1.0")]


@generator("version-file")
def version_file(opts: NoOptions, ctx: Context) -> list[ops.CreateFile]:
    """Add VERSION (it looks up a key that doesn't exist)."""
    versions = {"stable": "1.0"}
    return [ops.CreateFile("VERSION", versions["latest"] + "\n")]


@generator("routes")
def routes(opts: NoOptions, ctx: Context) -> list[Operation]:
    """Add a list of routes (it inserts the list, then edits it)."""
    return [
        ops.InsertInto("app.py", Module(), "ROUTES = []"),
        ops.AppendToList("app.py", Variable("ROUTES"), '"/users"'),
    ]
