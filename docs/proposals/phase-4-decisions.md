# Phase 4 decisions brief

**Status:** waiting for the maintainer's decisions. Once they're made, each one becomes an
ADR (or a design update), and this file is deleted before the code PRs merge. What the CLI
looks like as a result is in [`phase-4-mockups.md`](phase-4-mockups.md).

Phase 4 makes joinwright remember what it wrote, so a re-run can update its own output and
refuse to overwrite yours. Today a re-run only works when nothing changed: `CreateFile` on
a file with different content is a conflict even if joinwright wrote it and the generator
just improved, and an `InsertInto` statement edited by hand gets inserted a second time.

Each decision has options and a recommendation, then a **Decision** line for you. Answer in
review comments or in chat, e.g. "D1 A, D4 B but …".

| # | Decision | Recommendation |
|---|---|---|
| [D1](#d1-manifest-file-and-format) | Manifest file and format | `.joinwright/manifest.toml`, committed, hand-written TOML, no new dependency |
| [D2](#d2-what-is-recorded-for-a-generated-file) | What's recorded for a generated file | Path, generator, hash of the text written; no options, versions or timestamps |
| [D3](#d3-what-is-recorded-for-an-edit) | What's recorded for an edit | The op, anchor and the code itself; identity by meaning, definitions by name |
| [D4](#d4-what-a-re-run-does) | What a re-run does (the decision table) | Update what's untouched, stop on hand edits, skip what was removed |
| [D5](#d5-flags-and-scope) | `--overwrite`, `--keep`, `--restore` | As planned; each applies to the whole run |
| [D6](#d6-dry-runs-and-the-diff) | Dry runs, and whether the manifest is in the diff | Dry runs stop like real runs; the manifest isn't in the diff |
| [D7](#d7-joinwright-status) | `joinwright status` | One table of files and edits; exit code `0` |
| [D8](#d8-python-api-and-plain-execute) | Python API, and `execute()` without a generator | `run(..., on_hand_edit=, restore=)`; `execute()` has no manifest |
| [D9](#d9-checkpoints) | How the phase is split | Three PRs: this brief, files, edits and `status` |

Clear-cut parts, not up for decision unless you disagree:

- A manifest that can't be read (invalid TOML, unknown fields) or has a newer `version` is
  an error (exit `1`) that names the problem, and joinwright never overwrites it.
- The manifest is written in the same all-or-nothing step as the project files
  ([ADR-0005](../decisions/0005-project-paths-text-and-writes.md)), and only when a real run
  changes something in it.
- Entries are sorted (files by path; edits by path, generator, op, anchor, code), so the
  file is stable under re-runs and diffs and merges stay small.
- Hand edits stop a run with a new `HandEditError`, a `ConflictError`, so the exit code is
  `3`, as for conflicts today. The run's *Done when* is exactly that.

---

## D1. Manifest file and format

Design §9 proposes `.joinwright/manifest.toml`, committed to the user's repository.

- **A. TOML at `.joinwright/manifest.toml`, written by a small serializer in
  `manifest.py`, read with the standard library's `tomllib`** (recommended). The format is
  simple (two arrays of tables with string values), so writing it needs no library; that
  keeps `tomlkit` for Phase 5, where it edits users' TOML.
- **B. The same, written with `tomlkit`** now. One more dependency a phase early, for
  output we fully control.
- **C. JSON** (`.joinwright/manifest.json`). Standard library both ways, but multi-line
  code in edits (D3) becomes one long escaped line, which is hard to read in review.

A header comment says what the file is and that it should be committed. `version = 1` is
the first line after it.

> **Decision:**

---

## D2. What is recorded for a generated file

```toml
[[files]]
path = "app/routes/invoices.py"
generator = "route"
hash = "sha256:3f1c…"  # 64 hex digits in the file
```

- **a. The hash** is SHA-256 of the text joinwright wrote, after formatting, with line
  endings normalized to `\n` (as the plan says), so checking out on Windows doesn't count
  as an edit. **A.** exact text otherwise (recommended): predictable, and any change shows
  as a hand edit. **B.** for Python files, hash the syntax tree, so reformatting a
  generated file isn't a hand edit. Generated files are formatted when they're written
  (ADR-0011), so users rarely reformat them, and B hides real changes to comments.
- **b. Leave out** design §9's `[[runs]]` with an `options_hash`, the generator's package
  version, and any timestamp (recommended). Nothing in Phase 4 uses them; a version or a
  timestamp would change the file on every upgrade or run. Re-running all generators with
  their recorded options (a `regenerate` command) is a roadmap item that would add what it
  needs.
- **c. One generator owns a file.** If another generator's plan creates the same path with
  different content, that's a conflict (exit `3`), unless `--overwrite`, which also moves
  ownership.

> **Decision:**

---

## D3. What is recorded for an edit

Edits change files the user owns, so there's no file hash. What joinwright needs to know
on a re-run is: did I make this edit before, and is it still as I made it? Design §15 asks
for an identity that survives reformatting.

```toml
[[edits]]
path = "app/main.py"
generator = "route"
op = "InsertInto"
anchor = "the module"
code = "app.include_router(invoices.router)"
```

- **a. Record the code itself**, not a hash of it (recommended). It's short, readable in
  review (you can see what a generator inserted where), and comparing it by meaning, as the
  ops already do ([ADR-0015](../decisions/0015-anchors-and-code-ops.md)), survives
  reformatting. Multi-line code is a TOML multi-line string. `AddImport` records the import
  statement (`from app.routes import invoices`); `AppendToList` the value and the variable
  (`anchor = "variable 'ROUTES'"`).
- **b. Identity.** **A.** An edit is identified by its path, generator, op, anchor and
  code. A single `def` or `class` inserted with `InsertInto` is identified by its **name**
  instead of its code (recommended). Then a generator can change a function it inserted and
  joinwright updates it in place, if nobody edited it. Any other edit is identified by its
  code: a generator that changes `app.include_router(x)` to
  `app.include_router(x, prefix="/v1")` makes a new edit, and the old line stays (in the
  file and the manifest) until someone removes it: joinwright can't tell that no plan will
  produce it again (D4d). **B.** Also accept an explicit `id=` on `InsertInto` and
  `AppendToList`, so any statement can be updated in place. More to learn and to get
  wrong; worth adding once a real generator needs it (roadmap).
- **c. Changed or removed.** For a definition, "the name is there but the code differs" is
  *changed by hand*, and "the name is gone" is *removed by hand*. For other edits joinwright
  can't tell an edited statement from a removed one, so a missing statement is *removed by
  hand*. D4 says what each means.

This replaces ADR-0015's rule that a different definition of an existing name is always a
`ConflictError`: it stays a conflict only for definitions joinwright didn't insert.

> **Decision:**

---

## D4. What a re-run does

Design §9's table, made complete. "New output" is what the plan produces now; "recorded" is
the manifest; "on disk" is the project.

**Generated files** (`CreateFile`, `Render`):

| # | On disk vs. recorded | New output | Default | Flag |
|---|---|---|---|---|
| F1 | Not recorded, file absent | any | Create it, record it | |
| F2 | Not recorded, file present, same content | same | Record it (adopt) | |
| F3 | Not recorded, file present, different | differs | **Conflict**, exit `3` (as today) | `--overwrite` |
| F4 | Recorded, unchanged on disk | same | Nothing | |
| F5 | Recorded, unchanged on disk | differs | **Update it** (regenerate) | |
| F6 | Recorded, changed by hand | same as disk | Record the new hash (the edit matches the output) | |
| F7 | Recorded, changed by hand | differs | **Hand edit**, exit `3` | `--overwrite`, `--keep` |
| F8 | Recorded, deleted | any | **Skip with a warning** | `--restore` |

**Edits** (`AddImport`, `InsertInto`, `AppendToList`):

| # | Recorded? | In the file now | Default | Flag |
|---|---|---|---|---|
| E1 | No | not there | Apply it, record it | |
| E2 | No | already there | Record it (adopt) | |
| E3 | No, but a different definition of the name is | — | **Conflict**, exit `3` (ADR-0015) | `--overwrite` |
| E4 | Yes | as recorded | Nothing; for a definition whose new code differs, **update it** | |
| E5 | Yes (a definition) | changed by hand | **Hand edit**, exit `3` | `--overwrite`, `--keep` |
| E6 | Yes | removed | **Skip with a warning** | `--restore` |

Sub-questions:

- **a. Removed means "don't put it back"** (F8, E6; recommended). Deleting a generated file
  or a generated line is a deliberate act, and putting it back on every run would undo it.
  The run continues and warns; `--restore` brings it back. This is also what stops the
  duplicate `include_router` line today's re-run would insert after a hand edit. **B.**
  Treat removal like a change (exit `3`), so it's never silent; then every later run needs
  `--keep`.
- **b. One hand edit stops the whole run** (recommended), as any failed op does today:
  nothing is written, and the error lists every hand edit and conflict at once. **B.**
  Write everything else and report what was skipped: partial results are harder to reason
  about, and `--keep` already gives that on request.
- **c. After `--keep`**, the manifest keeps the old record, so the file still shows as
  *changed by hand* and the next run stops again (recommended). Recording your version
  instead would let the next run overwrite it silently, which is what Phase 4 is for. A
  3-way merge, on the roadmap, is the real fix for "keep my edit and take the update".
- **d. Records are never removed automatically.** A run of `route --name users` doesn't
  produce `route --name invoices`'s files, so an entry missing from one run's plan doesn't
  mean it's no longer generated. Removing records waits for delete ops (roadmap); until
  then, deleting a generated file leaves its record, shown as *deleted* by `status`.

> **Decision:**

---

## D5. Flags and scope

The plan names `--overwrite`, `--keep` and `--restore`.

- **A. Three boolean flags on `run`, each applying to every matching file and edit in the
  run** (recommended). `--overwrite` and `--keep` together are a usage error (exit `2`).
  `--restore` combines with either. Per-path flags (`--overwrite app/main.py`) can come
  later without breaking these.
- **B. `--on-hand-edit=stop|keep|overwrite`** instead of two flags. One option is easier to
  extend, but the plan, the design and the mockups' error hints read better with words a
  user can type directly.

> **Decision:**

---

## D6. Dry runs, and the diff

- **a. A dry run stops like a real run** (exit `3`, same message) when a hand edit or
  conflict would stop it (recommended), as conflicts do today. `--dry-run --overwrite`
  shows the diff that would replace the hand edits, so you can see what you'd lose before
  you lose it.
- **b. The manifest isn't in `Result.changes` or the diff** (recommended). It's
  bookkeeping, and its hashes would make every diff noisier. Applying a dry-run patch by
  hand still works: the next real run finds the files present with the same content and
  adopts them (F2, E2). The summary says when it was updated: "Created 1 file and modified
  2 files. Updated .joinwright/manifest.toml." **B.** Include it, so the patch is the
  complete change.

> **Decision:**

---

## D7. `joinwright status`

- **a. One table** (recommended): one row per recorded file and edit, with the generator,
  what it is, and its state: `ok`, `changed by hand` or `removed by hand` (for a file:
  `deleted`). A summary line counts what isn't `ok`. `--project` as for
  the other commands. No `--no-local`: `status` loads no generators and runs no project
  code; it reads only the manifest and the files.
- **b. Exit code `0`** whatever the state (recommended): `status` reports, like
  `git status`. A `--check` that exits non-zero for CI and pre-commit can come with the
  pre-commit hook on the roadmap.
- **c. Output stream:** the table to stdout, the summary to stderr, as `run` does.

> **Decision:**

---

## D8. Python API, and plain `execute()`

- **a. `joinwright.run(..., on_hand_edit="stop", restore=False)`**, with `on_hand_edit` one
  of `"stop"`, `"keep"`, `"overwrite"` (recommended). In Python a single parameter is
  easier than two exclusive booleans; the CLI maps its flags to it. `Result` gains
  `kept` and `skipped` (paths and edits it didn't write, and why), and warnings as today.
- **b. `execute(plan, project, ...)`** doesn't read or write the manifest (recommended): it
  has no generator name to record, and it's the low-level call for plans built by hand.
  `execute(..., generator="name")` turns the manifest on, which is what `run()` uses.
  **B.** Always use the manifest, recording `generator = ""` for plain plans: muddier
  records for little gain.

> **Decision:**

---

## D9. Checkpoints

The phase is likely over ~1,500 lines, so it's split up front:

1. **`Phase 4 (1/3)`**: this brief and the mockups, no code. The answers become ADRs and
   design updates in this PR.
2. **`Phase 4 (2/3)`**: `manifest.py` (format, reading, writing, hashing), generated files
   F1–F8 in the engine, the three flags, the new errors and `Result` fields.
3. **`Phase 4 (3/3)`**: edits E1–E6, `joinwright status`, and the showcase (hand-edit a
   generated file, see `status` and the blocked re-run, then `--keep` and `--overwrite`).

> **Decision:**
