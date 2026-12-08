# Phase 2 CLI mockups

**Status:** agreed in review of PR #5. These sessions were written by hand to agree on
what the CLI says and how it says it, **before** it's built. They follow the decisions in
ADRs [0002](../decisions/0002-cli-library.md) and
[0006](../decisions/0006-generator-api.md)–[0011](../decisions/0011-formatting.md), using
the `license` example generator. They are the spec for the CLI tests (Phase 2 (3/4)) and
the first version of `docs/showcase.md`, which is generated from real runs (Phase 2 (4/4)).
This file is deleted when the showcase replaces it.

Answers to the review questions are marked **Q… (decided)**.

**Updated in Phase 2 (3/4)** where the built CLI differs in wording: the conflict in §6
comes from `Render` (the `license` generator's op), the options error in §7 names the
generator as the library message does, the template error in §8 is one line, and §3 shows
the MIT text as the template wraps it. See the implementation notes in ADR-0010.

Conventions used below:

- Lines starting with `$` are commands; `[exit N]` shows the exit code when it isn't `0`.
- **stdout** carries the result (the diff, the list); **stderr** carries messages
  (summaries, warnings, errors). So `joinwright run … --dry-run > change.patch` gives a
  clean patch file.
- On a terminal, color is used as noted in *[brackets]*. Without a terminal, or with
  `NO_COLOR` set, there is no color.

**Q1 (decided):** yes, results on stdout and messages on stderr.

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

**Q2 (decided):** a table with a header and the source column, in the style of
`docker ps` / `docker images`.

## 2. `joinwright show <generator>`

```console
$ joinwright show license
license: Add a LICENSE file.
Source: built-in (joinwright.builtins.license)

Usage: joinwright run license [OPTIONS]

Options:
  --kind [mit|apache-2.0]   License to add.  [default: mit]
  --holder TEXT             Copyright holder; mit only.
  --year INTEGER            Copyright year; mit only.
```

- `--holder` and `--year` are optional because they only apply to MIT; the generator
  checks the combination itself (see §7). The options model can't express "required
  when `--kind mit`", so `--help` can only say it in the help text.

- The options part is identical to `joinwright run license --help`, which adds `run`'s own
  flags (`--dry-run`, `--project`, `--debug`).

**Q3 (decided):** templates are not listed.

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
+Permission is hereby granted, free of charge, to any person obtaining a copy of
+this software and associated documentation files (the "Software"), to deal in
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
  The file lines are the result (stdout); the count is a message (stderr).
- When the project root isn't the current directory (`--project`), paths are shown
  relative to the project and the summary says `in <project>`.

**Q4 (decided):** the summary is enough; use `--dry-run` to see the diff.

## 5. Re-run with nothing to do

```console
$ joinwright run license --holder "Ada Lovelace" --year 2026
Nothing to change; the project is already up to date.
```

## 6. Conflict with an existing file

```console
$ echo "All rights reserved." > LICENSE
$ joinwright run license --holder "Ada Lovelace" --year 2026
Error: Render 'LICENSE': the file already exists with different content, and joinwright won't overwrite it.
Move or delete LICENSE and run again.
[exit 3]
```

- Exit `3`: conflicts or hand edits blocked the run (design §11). Phase 4 adds
  `--overwrite`/`--keep`, and the hint will mention them then.

**Q5 (decided):** errors can carry a short **hint** that only names actions a CLI user can
take. The CLI prints it on its own line after the message. (The library wording "or change
the path in the plan" is dropped.)

## 7. Usage errors (exit 2)

```console
$ joinwright run license --year 2026
Usage: joinwright run license [OPTIONS]
Try 'joinwright run license --help' for help.

Error: Invalid options for generator 'license': --holder and --year are required for --kind mit.
[exit 2]
```

- This message comes from the generator's own `__post_init__` (a `ValueError`), shown as a
  usage error. A generator with a required field gets Click's own
  `Error: Missing option '--name'.` instead.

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

**Q6 (decided):** an unknown generator name is a usage error, exit `2`.

## 8. Errors in a generator or template (exit 1)

```console
$ joinwright run changelog
Error: Render 'CHANGELOG.md': template 'changelog.md.j2': 'project_name' is undefined. Variables provided: version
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

**Q7 (decided):** clash warnings are shown by `list` (for every clashing name), and by
`show` and `run` only for the name you asked about. `run` also says which generator it
actually used.

```console
$ joinwright list
Warning: generator 'license' from .joinwright/generators/license.py replaces the built-in one.
Warning: skipping generator 'yaml-config' from joinwright-broken 0.1.0: ModuleNotFoundError: No module named 'yaml'.
NAME          DESCRIPTION                              SOURCE
license       Our company license header.              project: .joinwright/generators/license.py
…
```

```console
$ joinwright show license
Warning: generator 'license' from .joinwright/generators/license.py replaces the built-in one.
license: Our company license header.
Source: project (.joinwright/generators/license.py)
…
```

```console
$ joinwright run license --holder "Ada Lovelace" --year 2026
Warning: running 'license' from .joinwright/generators/license.py, which replaces the built-in one.
created  LICENSE

Created 1 file.
```

```console
$ joinwright run changelog
created  CHANGELOG.md

Created 1 file.
```

- No warning for `changelog`: it doesn't clash, and the broken `joinwright-broken` package
  doesn't provide a generator called `changelog`.
- When three sources clash, the warning names both replaced ones: "…replaces the ones from
  joinwright-licenses 1.2.0 and the built-in one."
- Broken plugins follow the same rule: `list` warns about all of them; `show`/`run` warn
  only if the broken package provides the name you asked for. That's possible because an
  installed package's entry point names are its generator names ([ADR-0008](../decisions/0008-generator-discovery.md)), so they're
  known without importing the package. `run` and `show` import only the packages that
  provide that name.
- A project-local file that fails to import is always reported, since its generator names
  are only known after importing it. If the name you asked for isn't found, the error says
  that file may define it.
- Warnings go to stderr, prefixed with *[yellow]* `Warning:`.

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
