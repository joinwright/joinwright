# Phase 4 mockups

Hand-written sessions showing the Phase 4 decisions:
[ADR-0016](../decisions/0016-manifest-format.md) (the manifest),
[ADR-0017](../decisions/0017-regeneration-rules.md) (re-runs, rows F1–F8 and E1–E6) and
[ADR-0018](../decisions/0018-status-and-python-api.md) (`status` and the Python API).
They're the spec for the CLI tests, and the showcase replaces this file in
`Phase 4 (4/4)`.

They use the showcase's `editing` project: a small FastAPI app whose
[`route`](../../examples/showcase/editing/.joinwright/generators/routes.py) generator
renders `app/routes/<name>.py`, imports it in `app/main.py`, registers its router there
with `InsertInto`, and appends its path to `ROUTES` in `tests/test_smoke.py`. Hashes are
shortened here; the file has all 64 digits. Comments marked `# (…)` name the rule and
aren't output. The questions Q1–Q4 from the review are answered in place.

## 1. The first run writes the manifest

```console
$ joinwright run route --name invoices
modified app/main.py
created  app/routes/invoices.py
modified tests/test_smoke.py

Created 1 file and modified 2 files. Updated .joinwright/manifest.toml.   # (ADR-0017)
$ cat .joinwright/manifest.toml
# What joinwright generated in this project, so it can update its own output and
# protect your edits. Written by joinwright; commit it with your code.
version = 1

[[files]]
path = "app/routes/invoices.py"
hash = "sha256:7d2f0c…"
runs = [{ generator = "route", options = { name = "invoices" } }]

[[edits]]
path = "app/main.py"
op = "AddImport"
code = "from app.routes import invoices"
run = { generator = "route", options = { name = "invoices" } }

[[edits]]
path = "app/main.py"
op = "InsertInto"
anchor = { kind = "Module" }
position = "end"
code = "app.include_router(invoices.router)"
run = { generator = "route", options = { name = "invoices" } }

[[edits]]
path = "tests/test_smoke.py"
op = "AppendToList"
anchor = { kind = "Variable", name = "ROUTES" }
code = '"/invoices/"'
run = { generator = "route", options = { name = "invoices" } }
```

`AddImport` has no anchor, so its entry has none. Options at their default value are left
out of `run`. A second `joinwright run route --name users` adds a file and three edits,
each with `options = { name = "users" }`; the entries stay sorted. An anchor inside a
class is nested: `anchor = { kind = "Function", name = "load", within = { kind = "Class",
name = "Settings" } }`.

**Q1** (answered: yes). The header comment is the only prose in the file.

## 2. Regenerating after the generator changes

The generator's template gains a docstring. Nobody touched the generated file, so the
re-run updates it (F5); the edits are already there (E4).

```console
$ joinwright run route --name invoices --dry-run
--- a/app/routes/invoices.py
+++ b/app/routes/invoices.py
@@ -1,3 +1,5 @@
+"""Invoices."""
+
 from fastapi import APIRouter

 router = APIRouter(prefix="/invoices")

Dry run: would modify 1 file (app/routes/invoices.py). Nothing was written.
$ joinwright run route --name invoices
modified app/routes/invoices.py

Modified 1 file. Updated .joinwright/manifest.toml.
```

Today this re-run is a conflict, since the file exists with different content.

## 3. A generated file changed by hand

```console
$ cat >> app/routes/invoices.py <<'EOF'


@router.get("/{number}")
def get_invoice(number: int) -> dict[str, int]:
    return {"number": number}
EOF
$ joinwright status
PATH                     GENERATOR   WHAT                                     STATE
app/main.py              route       from app.routes import invoices          ok
app/main.py              route       app.include_router(invoices.router)      ok
app/routes/invoices.py   route       file                                     changed by hand
tests/test_smoke.py      route       "/invoices/" in ROUTES                   ok

1 file changed by hand.
```

`status` exits `0`. Rows are sorted by path, then as in the manifest.

**Q2** (answered: yes). `InsertInto` isn't named in `WHAT`: the code says what it is. Long
code is cut to fit the terminal with `…`.

If the new output were the same as your edited file (say the generator gained the same
route), the re-run would just record it (F6). Here it differs, so the re-run stops (F7):

```console
$ joinwright run route --name invoices
Error: 1 file was changed by hand since joinwright wrote it, and the new output differs:
  app/routes/invoices.py
Nothing was written.
Run with --dry-run --overwrite to see what would replace it; then --overwrite to replace it, or --keep to leave it as it is.
[exit 3]
```

The same run with `--dry-run` stops the same way. With `--overwrite` it shows what
you'd lose:

```console
$ joinwright run route --name invoices --dry-run --overwrite
--- a/app/routes/invoices.py
+++ b/app/routes/invoices.py
@@ -8,9 +8,3 @@
 @router.get("/")
 def list_invoices() -> list[dict[str, str]]:
     return []
-
-
-@router.get("/{number}")
-def get_invoice(number: int) -> dict[str, int]:
-    return {"number": number}

Dry run: would modify 1 file (app/routes/invoices.py). Nothing was written.
```

Keeping it (the record stays, so the next run stops again):

```console
$ joinwright run route --name invoices --keep
Warning: kept your changes to app/routes/invoices.py instead of writing joinwright's new version.
Nothing written; 1 file kept as changed by hand.
$ joinwright status
...
app/routes/invoices.py   route       file                                     changed by hand
...
```

Overwriting it:

```console
$ joinwright run route --name invoices --overwrite
modified app/routes/invoices.py

Modified 1 file. Updated .joinwright/manifest.toml.
$ joinwright run route --name invoices --keep --overwrite
Usage: joinwright run route [OPTIONS]
Try 'joinwright run route --help' for help.

Error: --keep and --overwrite can't be used together.
[exit 2]
```

**Q3** (answered: yes). The error lists every hand edit and conflict in the run, one per
line, then "Nothing was written." on its own line, then the hint.

### Only reformatted

The project runs `ruff format .` from pre-commit, but has no `[tool.joinwright.format]`,
so joinwright's output isn't formatted the same way. The generator hasn't changed, so the
file on disk and the new output have the same code and comments (`EditBackend.equivalent`):

```console
$ joinwright run route --name invoices
Error: 1 file was changed by hand since joinwright wrote it, and the new output differs:
  app/routes/invoices.py (only reformatted: same code and comments)
Nothing was written.
Configure [tool.joinwright.format] so joinwright formats its output the same way, then run again; or run with --overwrite or --keep.
[exit 3]
```

With the formatter configured, the new output matches the file, and the run just records
it (F6):

```console
$ joinwright run route --name invoices
Nothing to change; the project is already up to date. Updated .joinwright/manifest.toml.
```

## 4. An edit removed by hand

Someone removes the `include_router` line from `app/main.py` (they register routers
another way now). A re-run doesn't put it back (E6), and doesn't stop. The first real run
warns and marks the entry `removed = true`; later runs skip it quietly:

```console
$ joinwright status
PATH                     GENERATOR   WHAT                                     STATE
app/main.py              route       from app.routes import invoices          ok
app/main.py              route       app.include_router(invoices.router)      removed by hand
app/routes/invoices.py   route       file                                     ok
tests/test_smoke.py      route       "/invoices/" in ROUTES                   ok

1 edit removed by hand.
$ joinwright run route --name invoices
Warning: skipped an edit removed by hand from app/main.py: app.include_router(invoices.router). Run with --restore to put it back.
Nothing to change; the project is already up to date. Updated .joinwright/manifest.toml.
$ joinwright run route --name invoices
Nothing to change; the project is already up to date.
$ joinwright run route --name invoices --restore
modified app/main.py

Modified 1 file. Updated .joinwright/manifest.toml.
```

The first run changed no project file, but it marked the entry, so the summary mentions the
manifest. `--dry-run` doesn't mark, so it keeps warning until a real run does. `status`
still shows `removed by hand` after the mark: it reads the disk. If someone puts the line
back by hand, the next real run clears the mark and the entry is `ok` again.

Before Phase 4, a re-run after *changing* that line (say, adding `prefix="/v1"`) inserted
a second `app.include_router(invoices.router)`. Now the changed line counts as removed, so
it's skipped the same way.

## 5. A generated file deleted by hand

```console
$ rm app/routes/invoices.py
$ joinwright run route --name invoices
Warning: skipped app/routes/invoices.py, deleted by hand. Run with --restore to create it again.
Nothing to change; the project is already up to date. Updated .joinwright/manifest.toml.
$ joinwright run route --name invoices
Nothing to change; the project is already up to date.
$ joinwright status
...
app/routes/invoices.py   route       file                                     deleted
...

1 file deleted.
$ joinwright run route --name invoices --restore
created  app/routes/invoices.py

Created 1 file. Updated .joinwright/manifest.toml.
```

## 5a. After a generator upgrade

`route` now registers routers with a prefix: `app.include_router(x.router, prefix="/v1")`.
That's a new statement, so the re-run inserts it, and warns once (`stale = true`) that the
old line is no longer generated. Removing it is up to you until delete ops exist:

```console
$ joinwright run route --name invoices
Warning: app/main.py: app.include_router(invoices.router) is no longer generated by route --name invoices, but it's still in the file; remove it if the new code replaces it.
modified app/main.py

Modified 1 file. Updated .joinwright/manifest.toml.
$ joinwright status
...
app/main.py              route       app.include_router(invoices.router)      ok, no longer generated
app/main.py              route       app.include_router(invoices.router, pr…  ok
...
```

## 6. A function joinwright inserted, changed by hand

A generator that inserts a definition (not in the showcase yet) can update it in place,
until someone edits it (E4, E5):

```console
$ joinwright run health-check
Error: 1 edit was changed by hand since joinwright made it, and the new output differs:
  app/main.py: function 'health' (InsertInto at the end of the module)
Nothing was written.
Run with --dry-run --overwrite to see what would replace it; then --overwrite to replace it, or --keep to leave it as it is.
[exit 3]
```

A definition that joinwright didn't insert is still a conflict, as in ADR-0015 (E3), but
now with a hint:

```console
$ joinwright run health-check
Error: InsertInto 'app/main.py': the module already defines 'health', differently from the code to insert, and joinwright won't add a second definition.
Rename or remove the existing 'health' in app/main.py and run again, or run with --overwrite to replace it.
[exit 3]
```

## 7. Files joinwright didn't write

Unchanged from today (F3), except for the hint:

```console
$ echo "router = None" > app/routes/invoices.py
$ joinwright run route --name invoices
Error: Render 'app/routes/invoices.py': the file already exists with different content, and joinwright won't overwrite it.
Move or delete app/routes/invoices.py and run again, or run with --overwrite to replace it.
[exit 3]
```

A project whose files were generated before Phase 4 has no manifest. The first run adopts
every file and edit that already matches (F2, E2), so it only writes the manifest, and
says how much it recorded (**Q4**, answered: a count):

```console
$ joinwright run route --name invoices
Nothing to change; the project is already up to date. Recorded 4 existing files and edits in .joinwright/manifest.toml.
```

Another generator's plan creating a file that `route` recorded is a conflict unless the
content is identical; `--overwrite` takes it over (its `runs` becomes just that run).

## 8. A manifest joinwright can't use

```console
$ joinwright run route --name invoices
Error: Can't read .joinwright/manifest.toml: Expected '=' after a key in a key/value pair (at line 7, column 5).
Fix it, or restore it from version control; joinwright won't overwrite a manifest it can't read.
[exit 1]
$ joinwright status
Error: .joinwright/manifest.toml has version 2, but this joinwright (0.1.0) only reads version 1.
Upgrade joinwright to work on this project.
[exit 1]
```

## 9. From Python

```python
import joinwright

result = joinwright.run(
    "route", options={"name": "invoices"}, dry_run=False, on_hand_edit="keep", restore=True
)
result.kept  # (Kept(path="app/routes/invoices.py", what="file", reason="changed by hand"),)
result.skipped  # ()
result.manifest_updated  # False
```

`joinwright.execute(plan, ".", dry_run=False)` doesn't use the manifest;
`execute(..., generator="route", options={"name": "invoices"})` does.
