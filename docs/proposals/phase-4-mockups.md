# Phase 4 mockups

Hand-written sessions showing the recommendations in
[`phase-4-decisions.md`](phase-4-decisions.md). Once decided, they're the spec for the CLI
tests, and the showcase replaces this file in `Phase 4 (3/3)`.

They use the showcase's `editing` project: a small FastAPI app whose
[`route`](../../examples/showcase/editing/.joinwright/generators/routes.py) generator
renders `app/routes/<name>.py`, imports it in `app/main.py`, registers its router there
with `InsertInto`, and appends its path to `ROUTES` in `tests/test_smoke.py`. Hashes are
shortened here; the file has all 64 digits. Lines marked `# (D…)` refer to the brief and
aren't output. Questions for you are marked **Q1**, **Q2**, …

## 1. The first run writes the manifest

```console
$ joinwright run route --name invoices
modified app/main.py
created  app/routes/invoices.py
modified tests/test_smoke.py

Created 1 file and modified 2 files. Updated .joinwright/manifest.toml.   # (D6b)
$ cat .joinwright/manifest.toml
# What joinwright generated in this project, so it can update its own output and
# protect your edits. Written by joinwright; commit it with your code.
version = 1

[[files]]
path = "app/routes/invoices.py"
generator = "route"
hash = "sha256:7d2f0c…"

[[edits]]
path = "app/main.py"
generator = "route"
op = "AddImport"
code = "from app.routes import invoices"

[[edits]]
path = "app/main.py"
generator = "route"
op = "InsertInto"
anchor = "the module"
code = "app.include_router(invoices.router)"

[[edits]]
path = "tests/test_smoke.py"
generator = "route"
op = "AppendToList"
anchor = "variable 'ROUTES'"
code = '"/invoices/"'
```

`AddImport` has no anchor, so its entry has none. A second `joinwright run route --name
users` adds a file and three edits; the entries stay sorted.

**Q1.** Is the header comment right? It's the only prose in the file.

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

`status` exits `0` (D7b). Rows are sorted by path, then as in the manifest.

**Q2.** Is `WHAT` clear enough? `InsertInto` isn't named: the code says what it is. Long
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

The same run with `--dry-run` stops the same way (D6a). With `--overwrite` it shows what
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

Keeping it (D4c: the next run stops again):

```console
$ joinwright run route --name invoices --keep
Warning: kept app/routes/invoices.py as changed by hand; joinwright's new version wasn't written.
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

**Q3.** The error lists every hand edit and conflict in the run, one per line. Is
"Nothing was written." on its own line, before the hint, the right place for it?

## 4. An edit removed by hand

Someone removes the `include_router` line from `app/main.py` (they register routers
another way now). A re-run doesn't put it back (D4a, E6), and doesn't stop:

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
Nothing to change; the project is already up to date.
$ joinwright run route --name invoices --restore
modified app/main.py

Modified 1 file.
```

The manifest didn't change, so the summary doesn't mention it. Before Phase 4, a re-run
after *changing* that line (say, adding `prefix="/v1"`) inserted a second
`app.include_router(invoices.router)`. Now the changed line counts as removed (D3c), so
it's skipped with the same warning.

## 5. A generated file deleted by hand

```console
$ rm app/routes/invoices.py
$ joinwright run route --name invoices
Warning: skipped app/routes/invoices.py, deleted by hand. Run with --restore to create it again.
Nothing to change; the project is already up to date.
$ joinwright status
...
app/routes/invoices.py   route       file                                     deleted
...

1 file deleted.
$ joinwright run route --name invoices --restore
created  app/routes/invoices.py

Created 1 file.
```

## 6. A function joinwright inserted, changed by hand

A generator that inserts a definition (not in the showcase yet) can update it in place,
until someone edits it (D3b, E4, E5):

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
every file and edit that already matches (F2, E2), so it only writes the manifest:

```console
$ joinwright run route --name invoices
Nothing to change; the project is already up to date. Updated .joinwright/manifest.toml.
```

**Q4.** Should adopting be this quiet? The alternative is a line per adopted file.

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
result.kept  # (Kept(path="app/routes/invoices.py", reason="changed by hand"),)
result.skipped  # ()
```

`joinwright.execute(plan, ".", dry_run=False)` doesn't use the manifest;
`execute(..., generator="route")` does (D8b).
