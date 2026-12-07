# Phase 2 CLI mockups

**Status:** draft for review. These sessions are written by hand to agree on what the CLI
says and how it says it, **before** it's built. They assume the recommendations in
[`phase-2-decisions.md`](phase-2-decisions.md) and the `license` example generator. Once
agreed, they become the CLI tests and the first version of `docs/showcase.md` (generated
from real runs, Phase 2 (4/4)), and this file is deleted.

Comment on any line: wording, layout, what's shown, what's missing. Questions I have are
marked **Q**.

Conventions used below:

- Lines starting with `$` are commands; `[exit N]` shows the exit code when it isn't `0`.
- **stdout** carries the result (the diff, the list); **stderr** carries messages
  (summaries, warnings, errors). So `joinwright run … --dry-run > change.patch` gives a
  clean patch file.
- On a terminal, color is used as noted in *[brackets]*. Without a terminal, or with
  `NO_COLOR` set, there is no color.

**Q1.** Is the stdout/stderr split right? The alternative is everything on stdout, which
is simpler but makes the diff harder to pipe.

---

## 1. `joinwright list`

```console
$ joinwright list
NAME          DESCRIPTION                              SOURCE
changelog     Add a CHANGELOG.md in Keep a Changelog…  project: .joinwright/generators/docs.py
license       Add a LICENSE file.                      built-in
router        Add a FastAPI router and register it.    joinwright-fastapi 0.3.0
```

- Sorted by name. Descriptions are truncated to fit the terminal width (full text in
  `show`).
- With no generators except built-ins, the same table with one row.

**Q2.** Table with a header, or a plainer `name  description` list without the source
column (with the source only in `show`)?

## 2. `joinwright show <generator>`

```console
$ joinwright show license
license: Add a LICENSE file.
Source: built-in (joinwright.builtins.license)

Usage: joinwright run license [OPTIONS]

Options:
  --holder TEXT             Copyright holder, e.g. 'Ada Lovelace'.  [required]
  --year INTEGER            Copyright year.  [required]
  --kind [mit|apache-2.0]   [default: mit]
```

- The options part is identical to `joinwright run license --help`, which adds `run`'s own
  flags (`--dry-run`, `--project`, `--debug`).

**Q3.** Should `show` also list the generator's templates? Useful for authors, noise for
users. My suggestion is to leave them out.

## 3. Dry run

```console
$ joinwright run license --holder "Ada Lovelace" --year 2026 --dry-run
--- /dev/null
+++ b/LICENSE
@@ -0,0 +1,21 @@
+MIT License
+
+Copyright (c) 2026 Ada Lovelace
+
+Permission is hereby granted, free of charge, to any person obtaining a copy
+of this software and associated documentation files (the "Software"), to deal
…
+SOFTWARE.

Dry run: would create 1 file (LICENSE). Nothing was written.
```

- *[bold]* `---`/`+++` headers, *[cyan]* `@@` lines, *[green]* `+` lines, *[red]* `-` lines.
- The last line goes to stderr.

## 4. Real run

```console
$ joinwright run license --holder "Ada Lovelace" --year 2026
created  LICENSE

Created 1 file.
```

- One line per changed file: `created` / `modified` *[green / yellow]*, then a count.
- When the project root isn't the current directory (`--project`), paths are shown
  relative to the project and the summary says `in <project>`.

**Q4.** Is this enough output for a real run, or should it also print the diff (or a
`+21 -0` per file, like `git diff --stat`)?

## 5. Re-run with nothing to do

```console
$ joinwright run license --holder "Ada Lovelace" --year 2026
Nothing to change; the project is already up to date.
```

## 6. Conflict with an existing file

```console
$ echo "All rights reserved." > LICENSE
$ joinwright run license --holder "Ada Lovelace" --year 2026
Error: CreateFile 'LICENSE': the file already exists with different content, and
joinwright won't overwrite it. Move or delete the file, or change the path in the plan.
[exit 3]
```

- Exit `3`: conflicts or hand edits blocked the run (design §11). Phase 4 adds
  `--overwrite`/`--keep`, and the message will mention them then.
- "change the path in the plan" is library wording; for a CLI user it isn't actionable.

**Q5.** Should the CLI word conflict errors differently (e.g. "…Move or delete LICENSE
and run again.")? I'd do this by giving `ConflictError` a short `hint` the CLI can show
instead of the library wording.

## 7. Usage errors (exit 2)

```console
$ joinwright run license --year 2026
Usage: joinwright run license [OPTIONS]
Try 'joinwright run license --help' for help.

Error: Missing option '--holder'.
[exit 2]
```

```console
$ joinwright run license --holder Ada --year next
Usage: joinwright run license [OPTIONS]
Try 'joinwright run license --help' for help.

Error: Invalid value for '--year': 'next' is not a valid integer.
[exit 2]
```

```console
$ joinwright run licence
Error: No generator named 'licence'. Did you mean 'license'?
Run 'joinwright list' to see all generators.
[exit 2]
```

**Q6.** Is an unknown generator name a usage error (`2`, as above) or a general error
(`1`)? I'd say `2`: it's a typo in the command line.

## 8. Errors in a generator or template (exit 1)

```console
$ joinwright run changelog
Error: Render 'CHANGELOG.md': template 'changelog.md.j2': 'project_name' is undefined.
Variables provided: version
(Run with --debug to see the full traceback.)
[exit 1]
```

```console
$ joinwright run changelog
Error: Generator 'changelog' failed: KeyError: 'version'
  in .joinwright/generators/docs.py, line 12, in changelog
(Run with --debug to see the full traceback.)
[exit 1]
```

- Errors from joinwright itself show only the message. Unexpected exceptions raised by a
  generator's own code also show the generator's file and line, since that's where the
  author needs to look.
- `--debug` prints the full traceback instead.

## 9. Warnings

```console
$ joinwright list
Warning: generator 'license' from .joinwright/generators/license.py replaces the built-in one.
Warning: skipping generators from joinwright-broken 0.1.0: ImportError: No module named 'yaml'.
NAME          DESCRIPTION                              SOURCE
license       Our company license header.              project: .joinwright/generators/license.py
…
```

- Warnings go to stderr, *[yellow]* `Warning:`, and are shown by every command that
  discovers generators (`list`, `show`, `run`).

**Q7.** Should clash warnings show on every `run`, or only in `list`/`show`? Every `run` is
safer (you see that a local file replaced something) but noisy if the override is
deliberate.

## 10. Top level

```console
$ joinwright
Usage: joinwright [OPTIONS] COMMAND [ARGS]...

  Write code generators with safe, syntax-aware edits.

Options:
  --version  Show the version and exit.
  --help     Show this message and exit.

Commands:
  list  List available generators.
  run   Run a generator.
  show  Show a generator's description and options.
```

```console
$ joinwright --version
joinwright 0.0.1
```
