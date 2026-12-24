# 0016: The manifest: format and what it records

- **Status:** Accepted (maintainer decisions in PR #12)
- **Date:** 2026-12-08
- **Phase:** 4
- **Extended by:** [ADR-0033](0033-recording-what-was-there-before-joinwright.md) (`adopted`, and `version = 2`)

## Context

Phase 4 makes joinwright remember what it wrote, so a re-run can update its own output and
refuse to overwrite the user's edits ([ADR-0017](0017-regeneration-rules.md)). Design §9
sketched a manifest with `[[runs]]`, `[[files]]` and `[[snippets]]` and left the identity of
an inserted snippet open (§15). The record must be versioned, readable in review, stable
under re-runs, and survive the user reformatting their files.

## Decision

### File and format

- **`.joinwright/manifest.toml`**, committed with the project's code. A header comment says
  what it is and to commit it; `version = 1` follows.
- **Written by a small serializer in `manifest.py`, read with `tomllib`.** The format is
  ours and simple, so writing it needs no library (`tomlkit` comes in Phase 5 for users'
  TOML). Multi-line code is a TOML multi-line string.
- **Errors.** A manifest that isn't valid TOML, has unknown fields or a newer `version` is
  an error (exit `1`) that names the problem; joinwright never overwrites it.
- **Writes** happen in the same all-or-nothing step as the project files
  ([ADR-0005](0005-project-paths-text-and-writes.md)), and only when a real run changes
  something in the manifest. Dry runs never write it.
- **Sorted entries:** files by path; edits by path, then run, op, anchor, position and code.
  Re-running a generator leaves the file byte-for-byte the same, and diffs and merges stay
  small.

### The run key

Every entry records which run made it: the generator and the options it was given.

```toml
run = { generator = "route", options = { name = "invoices" } }
```

- **Readable, not a hash**, so a warning can name the run (`route --name invoices`), a
  reviewer can read it, and a future `regenerate` command could re-run it.
- **Normalized by leaving out options at their default value**, so adding an option with a
  default to a generator doesn't change the key of everything it made before, and passing
  a default explicitly gives the same key as leaving it out. Required options are always
  written. A run without non-default options is `run = { generator = "license" }`.
- **Values are written through the option's type** ([ADR-0007](0007-options-to-cli-flags.md)):
  `str`, `int`, `float`, `bool` as themselves, an `Enum` as its value, a `Path` as a POSIX
  string, `list[str]` as an array. An option that is `None` is left out (`T | None`
  options default to `None`).
- **Options are stored in the committed manifest**, so a generator option must not carry a
  secret. Letting a generator mark an option as not recorded is on the roadmap.
- **What the key does in Phase 4:** it tells one run's entries from another's (`route
  --name invoices` from `route --name users`), and lets a run notice entries it made before
  but no longer produces ([ADR-0017](0017-regeneration-rules.md)). It makes a generator
  upgrade's duplicate *visible*, not impossible: if `route` changes
  `app.include_router(x)` to `app.include_router(x, prefix="/v1")`, the re-run still inserts
  the new line, and warns that the old one is no longer generated. Replacing it waits for
  the delete ops on the roadmap.

If a generator changes an option's default, old entries keep the old key, so the warning
for them is silenced rather than raised. That's rarer and less harmful than every entry
being reported after any upgrade that adds an option.

### Generated files

```toml
[[files]]
path = "app/routes/invoices.py"
hash = "sha256:7d2f0c…"  # 64 hex digits
runs = [{ generator = "route", options = { name = "invoices" } }]
```

- **`hash`** is the SHA-256 of the text joinwright wrote, after formatting, with line
  endings normalized to `\n`, so a checkout on Windows isn't a hand edit. Any other change
  to the text is one; reformatting is recognized in the error, not in the hash
  ([ADR-0017](0017-regeneration-rules.md)).
- **`runs`** is a sorted list, because several runs can write the same file with the same
  content (`route --name invoices` and `route --name users` rendering a shared
  `app/routes/__init__.py`). Runs of **different generators** may share a file only while
  their content is identical; different content is a conflict (exit `3`), and
  `--overwrite` replaces `runs` with just the run that overwrote it.
- No package versions, timestamps or `[[runs]]` table: a version or a timestamp would
  change the file on every upgrade or run, and nothing in Phase 4 reads them.

### Edits

```toml
[[edits]]
path = "app/main.py"
op = "InsertInto"
anchor = { kind = "Module" }
position = "end"
code = "app.include_router(invoices.router)"
run = { generator = "route", options = { name = "invoices" } }
```

- **The code itself is recorded**, not a hash: it's short, and a reviewer can see what a
  generator inserted where. It's compared by meaning, as the ops already do
  ([ADR-0015](0015-anchors-and-code-ops.md)), so reformatting the file doesn't break the
  match. `AddImport` records the import statement (`code = "from app.routes import
  invoices"`) and no anchor; `AppendToList` records the variable and the value
  (`anchor = { kind = "Variable", name = "ROUTES" }`, `code = '"/invoices/"'`).
- **Anchors are stored as data**, not as `describe()`'s wording, which may change:
  `{ kind = "Function", name = "load", within = { kind = "Class", name = "Settings" } }`.
  Each anchor's fields are written by name, `within` nested the same way, and `None`
  fields left out. `InsertInto` records its `position`. `status` renders anchors with
  `describe()`.
- **Identity.** An edit is identified by its path, run, op, anchor, position and code,
  compared by meaning (the same text, or `equivalent` code for the file's backend). A single `def` or `class` inserted with `InsertInto` is identified
  by its **name** instead of its code, so a generator can change a function it inserted and
  joinwright updates it in place, if nobody edited it. No explicit `id=` yet: worth adding
  once a real generator needs to update a statement that isn't a definition.

### Anchors and ops from installed packages

ADR-0015 lets packages add anchors, and ADR-0014 lets them add ops. Built-in kinds keep
their short names (`"Function"`, `"InsertInto"`); a package's are written
`"package.module:ClassName"`. They must be dataclasses whose fields are strings, numbers,
booleans, `None`, tuples of those, or nested anchors; a package op's fields other than
`path` are written by name in a `fields = { … }` table.

- **Checked before anything runs**, like edit backends: an op or anchor that can't be
  recorded is a `PlanError` naming the op and the field, raised before the first op is
  applied, so "Nothing was written" stays true.
- **Reading never imports what the manifest names.** A `module:ClassName` kind is looked up
  only among modules already imported by loading the installed edit backends. `status`
  shows an entry of an unknown kind as `unknown kind`, and `run` leaves it alone.

## Alternatives considered

- **`tomlkit`, or JSON.** `tomlkit` is a dependency a phase early for output we control;
  JSON makes multi-line code one long escaped line.
- **A hash of the options**, as design §9 sketched. Stable, but can't be shown in a warning
  or re-run, and hides what was recorded.
- **Including options at their default.** Any new option would change every existing key,
  and each entry would be reported as no longer generated after the upgrade.
- **One generator per file, without `runs`.** Two runs writing a shared file would make one
  of them look stale.
- **Hashing the syntax tree of Python files**, so reformatting isn't a hand edit. Hides real
  changes to comments; generated files are formatted when they're written (ADR-0011), and
  the hand-edit error recognizes reformatting instead.
- **Anchors as `describe()` text** (the brief's first draft). Records would stop matching
  when the wording changes.

## Consequences

- `manifest.py` needs a writer, a reader with strict validation, the run key's
  normalization, and anchor and op serialization, all with round-trip tests.
- The engine checks every op and anchor can be recorded before applying any op, when it
  runs with the manifest.
- The roadmap gains options kept out of the manifest, and a `regenerate` command that
  re-runs recorded runs.
