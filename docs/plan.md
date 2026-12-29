# joinwright implementation plan

This is the handoff document for building joinwright. It is written for the agent (or
person) doing the implementation and is meant to be read in full before starting.

- **What we're building and why:** [`design.md`](design.md)
- **What comes after this plan:** [`roadmap.md`](roadmap.md)
- **Decisions made so far:** [`decisions/`](decisions/)
- **How releases work:** [`../RELEASING.md`](../RELEASING.md)

## Phase status

Update this table in every phase PR.

| Phase | Title | Status | PR |
|---|---|---|---|
| 0 | Foundation: project type, tooling, coverage gate | Done | [#3](https://github.com/joinwright/joinwright/pull/3) |
| 1 | Core model: plans, file ops, engine, diffs | Done | [#4](https://github.com/joinwright/joinwright/pull/4) |
| 2 | CLI, generator registry, first runnable demo, showcase | Done | [#5](https://github.com/joinwright/joinwright/pull/5) (1/4), [#6](https://github.com/joinwright/joinwright/pull/6) (2/4), [#7](https://github.com/joinwright/joinwright/pull/7) (3/4), [#8](https://github.com/joinwright/joinwright/pull/8) (4/4) |
| 3 | Python edit backend (libcst) | Done | [#9](https://github.com/joinwright/joinwright/pull/9) (1/3), [#10](https://github.com/joinwright/joinwright/pull/10) (2/3), [#11](https://github.com/joinwright/joinwright/pull/11) (3/3) |
| 4 | Manifest and regeneration safety | Done | [#12](https://github.com/joinwright/joinwright/pull/12) (1/3), [#13](https://github.com/joinwright/joinwright/pull/13) (2/3), [#14](https://github.com/joinwright/joinwright/pull/14) (3/4), [#15](https://github.com/joinwright/joinwright/pull/15) (4/4) |
| 5 | Config backends and marked regions | Done | [#16](https://github.com/joinwright/joinwright/pull/16) (1/3), [#17](https://github.com/joinwright/joinwright/pull/17) (2/3), [#18](https://github.com/joinwright/joinwright/pull/18) (3/3) |
| 6 | First real generator, end to end | Done | [#19](https://github.com/joinwright/joinwright/pull/19) |
| 7 | Generator authoring: plugins, testing helpers, scaffolding | Done | [#20](https://github.com/joinwright/joinwright/pull/20) (1/4), [#21](https://github.com/joinwright/joinwright/pull/21) (2/4), [#23](https://github.com/joinwright/joinwright/pull/23) (3/4), [#24](https://github.com/joinwright/joinwright/pull/24) (4/4) |
| 8 | Second language backend: TypeScript via tree-sitter | Done | [#25](https://github.com/joinwright/joinwright/pull/25) (1/2), [#26](https://github.com/joinwright/joinwright/pull/26) (2/2) |
| 9 | Hardening and 0.1.0 release | Done | [#27](https://github.com/joinwright/joinwright/pull/27) (1/3), [#28](https://github.com/joinwright/joinwright/pull/28) (fix), [#29](https://github.com/joinwright/joinwright/pull/29) (2/3), [#30](https://github.com/joinwright/joinwright/pull/30) (3/3) |
| 10 | Re-running a generator as a project changes | Done | [#31](https://github.com/joinwright/joinwright/pull/31) (1/3), [#32](https://github.com/joinwright/joinwright/pull/32) (2/3), [#33](https://github.com/joinwright/joinwright/pull/33) (3/3) |
| 11 | Cleaning up after generators, and checking them | In review | [#35](https://github.com/joinwright/joinwright/pull/35) (1/4), [#36](https://github.com/joinwright/joinwright/pull/36) (2/4), [#38](https://github.com/joinwright/joinwright/pull/38) (3/4), [#39](https://github.com/joinwright/joinwright/pull/39) (4/4), [#40](https://github.com/joinwright/joinwright/pull/40) (fix), [#41](https://github.com/joinwright/joinwright/pull/41) (fix, TypeScript), [#42](https://github.com/joinwright/joinwright/pull/42) (comments), [#43](https://github.com/joinwright/joinwright/pull/43) (comments, TypeScript), [#45](https://github.com/joinwright/joinwright/pull/45) (fix, packages) |

Statuses: *Not started* → *In progress* → *In review* (PR open) → *Done* (PR merged).

---

## Working rules

These apply to every phase. Follow them even when a phase description doesn't repeat them.

### One phase, one branch, one PR — then stop

1. Start each phase from an up-to-date `main` on a new branch named `phase-<N>-<slug>`,
   e.g. `phase-1-core-model`.
2. Commit in small, logical steps with clear messages. Don't add AI co-author or
   attribution trailers to commit messages.
3. When the phase is complete and all checks pass locally, push and open a PR into `main`
   titled `Phase <N>: <title>`, using the PR template below.
4. **Stop after opening the PR.** Do not start the next phase until the maintainer has
   reviewed and merged it. Address review comments on the same branch.
5. **Never merge PRs, push to `main`, create tags or releases, or publish to PyPI or
   TestPyPI.** The maintainer does those.

A phase may be split into more than one PR if it grows too large to review comfortably
(roughly more than ~1,500 changed lines excluding snapshots and lockfile). Say so in the
first PR and number them `Phase <N> (1/2)`, etc.

### How phases are run after Phase 2

Phase 2 was a hands-on trial (see *How this phase is run* there). The maintainer's
decision in the review of #8 on what to keep:

- **Decisions brief and mockups before code** only in **Phases 4 and 7**: their first PR
  contains a decisions brief and mockups (manifest format and hand-edit flow; authoring
  API, `joinwright.testing` and scaffolding output), and no code. The answers become ADRs
  before implementation starts. Other phases follow the standard rules above. *(Phases 10
  and 11 start with one too, as the maintainer asked.)*
- **The maintainer writes a generator themselves** in **Phases 6 and 7**, once the API it
  needs exists on the branch, as in Phase 2 (2/4).
- **Checkpoint PRs** (numbered `Phase <N> (1/3)`, …, each stopping for review) only when a
  phase would exceed the ~1,500-line guideline. Plan the split up front and state it in
  the first PR; don't default to one large PR.

### Quality gates (all must pass before opening a PR)

```bash
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest            # includes the coverage gate from Phase 0 on
```

- **Partial test runs:** the coverage gate fails any run of a subset of the tests, so run a
  single file with `uv run pytest --no-cov <path>`. The gate only counts on a full run.

- **Formatting includes the docs:** ruff also formats Python code blocks in Markdown files,
  so run `uv run ruff format .` after editing docs, not just code.
- **Coverage:** ≥ 95% line and branch coverage overall, and new modules should be close to
  100%. Don't lower the threshold. `# pragma: no cover` needs a comment explaining why, and
  should be rare (e.g. `if TYPE_CHECKING:` blocks, `Protocol` bodies).
- **Tests come with the code**, in the same PR. See the testing strategy in
  [`design.md` §13](design.md#13-testing-strategy).
- **Types:** mypy strict passes. Public API is fully typed and has docstrings.
- **Dependencies:** add them with `uv add` (or `uv add --dev` / `--optional <extra>`) so
  `uv.lock` stays in sync. A new runtime dependency needs a line in the PR description
  saying why, and an ADR if it's significant (see below).

### Keep the docs current

Docs are part of the deliverable, not an afterthought. In every phase PR:

- **`docs/plan.md`**: update the phase status table, tick off completed tasks, and note any
  deviations from the plan under the phase's *Notes* heading.
- **`docs/design.md`**: update any section the phase changed or settled. Remove
  *(to be refined)* markers once a section is settled. Move answered items out of
  *Open questions*.
- **`docs/decisions/`**: add an ADR for each significant decision (see below).
- **`CHANGELOG.md`**: add user-visible changes under an `## Unreleased` heading.
- **`README.md`**: keep it current, with full URLs as links, since PyPI shows it too.
- **`docs/showcase.md`** (from Phase 2): update it whenever a user-visible feature lands.
- **`docs/roadmap.md`**: if you discover something worth doing later, add it there instead
  of expanding the current phase.
- **`README.md`**: keep the short description and quickstart accurate.

### Decisions

- **Significant decision** = anything that's hard to change later or that a reviewer would
  want to weigh in on: public API shape, new runtime dependency, file formats (manifest),
  CLI behavior and exit codes, security-relevant behavior, dropping something from scope.
- Record it as an ADR in `docs/decisions/NNNN-short-title.md`. `joinwright run adr --title "…"
  --phase N` creates it with the next number;
  [`docs/decisions/template.md`](decisions/template.md) shows the format.
- If the decision is clear-cut, make it, record it with status **Accepted**, and mention it
  in the PR.
- If it's a genuine judgment call the maintainer should make, pick the option you
  recommend, implement it, record the ADR as **Proposed**, and list it under
  *Decisions for review* in the PR. Don't block waiting for an answer.
- Small decisions (naming of internals, test layout) don't need an ADR.

### The showcase document

`docs/showcase.md` shows what joinwright can do **right now**, with real commands and real
output. It starts in Phase 2, when there's something to run, and grows with each phase.

- Each example runs against a small fixture project in `examples/showcase/`.
- The command output blocks in the document are **generated**, not hand-written, by
  `scripts/update_showcase.py`. Running it rewrites the blocks; running it with `--check`
  exits non-zero if the document is stale. CI runs the `--check` form.
- Only show features that are merged and working. Planned features belong in the roadmap.

### PR template

```markdown
## Phase <N>: <title>

### What this phase delivers
<2–5 bullets, user-visible where possible>

### How to try it
<commands the reviewer can run, or "see docs/showcase.md §…">

### Changes to the plan or design
<deviations from docs/plan.md, design.md sections updated, or "none">

### Decisions for review
<links to ADRs with status Proposed, each with a one-line summary, or "none">

### Checks
- [ ] ruff check / ruff format --check
- [ ] mypy
- [ ] pytest with coverage ≥ 95% (line + branch): <actual number>
- [ ] docs updated: plan status, design, ADRs, CHANGELOG, showcase (from Phase 2)

### Next phase
<one line on what Phase N+1 will tackle, and anything learned here that affects it>
```

---

## Phase 0: Foundation

**Goal:** the project is set up correctly for a library with a CLI, and the quality gates
(including coverage) are enforced before any real code exists.

### Tasks

- [x] **Confirm the uv project type.** The repo was created with `uv init --lib`
  (`uv_build` backend, `src/` layout, `py.typed`). Verify and record the outcome in
  [ADR-0001](decisions/0001-library-with-cli.md). Expected outcome: **keep it as a
  library** and add a console script, because:
  - joinwright's main users are generator authors who `import joinwright`, so it must be an
    installable, importable package with a build backend and typed API;
  - `uv init --app --no-package` creates a project with no build system that can't be
    installed or published, which is wrong here;
  - `uv init --app --package` (and, since uv 0.13, plain `uv init --app`) is the same as a
    library plus a `[project.scripts]` entry, so adding the script to the current setup gets
    the CLI without changing anything else.

  If you find a reason this is wrong, say so in the ADR and the PR instead of silently
  restructuring.
- [x] Add `[project.scripts] joinwright = "joinwright.cli:main"` with a minimal
  `joinwright.cli.main` that prints the version and usage, plus a `--version` flag. (The
  real CLI comes in Phase 2.)
- [x] Expose `joinwright.__version__` from package metadata (`importlib.metadata`). Remove
  the `hello()` placeholder and `tests/test_sample.py`.
- [x] Add dev dependencies: `pytest-cov`, `hypothesis`. Configure coverage in
  `pyproject.toml`: `branch = true`, `source = ["joinwright"]`, `fail_under = 95`,
  `show_missing = true`, and add `--cov` to pytest's default options so the gate runs on
  plain `uv run pytest`.
- [x] Update `.github/workflows/ci.yml` to run the coverage gate and publish a coverage
  summary to the job summary. Keep the Python 3.13 and 3.14 matrix.
  *(3.15 added in Phase 7 (4/4).)*
- [x] Create `docs/decisions/` with `template.md`, and check ADR-0001 and ADR-0002 (already
  drafted) still reflect reality.
- [x] Add an `## Unreleased` section to `CHANGELOG.md` in
  [Keep a Changelog](https://keepachangelog.com/) style, including a retroactive `0.0.1`
  entry ("Initial placeholder release").
- [x] Expand `README.md` slightly: one paragraph on what joinwright is, status ("early
  development, not usable yet"), links to `docs/design.md` and `docs/roadmap.md`.

### Done when

- `uv run joinwright --version` prints the version.
- CI fails if coverage drops below 95%.
- ADR-0001 is **Accepted** (or the PR explains why not).

---

## Phase 1: Core model

**Goal:** a library-only core that can take a plan of file-creation ops, apply it in memory,
and produce a diff or write the files. No CLI, no AST editing yet.

### Tasks

- [x] `errors.py`: exception hierarchy rooted at `JoinwrightError`.
- [x] `plan.py` and `ops/files.py`: `Plan`, base `Operation`, `CreateFile`, `Render`. Ops are
  frozen dataclasses with validation of paths (relative, no `..` escaping the project).
- [x] `render.py`: Jinja2 environment with `StrictUndefined`, `keep_trailing_newline=True`,
  loading templates relative to a given directory or package.
- [x] `workspace.py`: in-memory view of the project that reads files lazily and tracks
  changes. Handles text encoding (UTF-8) and newline style (preserve the file's existing
  style; default `\n`).
- [x] `engine.py`: `execute(plan, project, *, dry_run) -> Result`, following the pipeline in
  [design §7](design.md#7-execution-pipeline) minus manifest and formatting. Writes are
  done via temp file + rename.
- [x] `diff.py`: unified diff of the whole plan, with new/deleted file headers.
- [x] `CreateFile` on an existing file: no-op if identical, error if different (the manifest
  will refine this in Phase 4).
- [x] Public API re-exported from `joinwright/__init__.py`.

### Tests

- Path validation edge cases, rendering (undefined variable is an error), workspace newline
  handling, diff output (snapshot tests), dry run writes nothing, real run writes exactly
  the diffed changes, idempotency (running a plan twice → second run has an empty diff).

### Done when

- From Python, a test can build a plan with `Render` and `CreateFile`, see the diff, apply it
  to a temp directory, and re-run it with no changes.

---

## Phase 2: CLI, generators, first runnable demo

**Goal:** a user can define a generator, list it, and run it from the command line with a
dry-run diff. This is the first phase with something to show, so the showcase starts here.

### How this phase is run (hands-on trial)

The maintainer wants more direct input on this phase. For Phase 2 only, these steps
replace "pick an option, implement it, record it as Proposed":

1. **Decisions first.** PR `Phase 2 (1/4)` contains a decisions brief and CLI mockups
   (`docs/proposals/`), and no code. The maintainer decides; the answers become ADRs and
   design updates in that PR, and the decisions brief is deleted before it merges. The
   agreed CLI mockups stay until the showcase replaces them in `(4/4)`.
2. **Agreed output.** The mockups, as decided, are the spec for the CLI tests and the
   showcase.
3. **Maintainer writes the example generator** on the `Phase 2 (2/4)` branch once the
   generator API exists there. The implementer wires it in and tests it.
4. **Checkpoints.** `(2/4)` generator API, context, discovery and `joinwright.run()`;
   `(3/4)` CLI, options and formatting hook; `(4/4)` showcase and its CI check. Each
   checkpoint stops for review, like a phase.

Afterwards, decide whether to keep this way of working for later phases. *(Decided in the
review of #8: see* How phases are run after Phase 2 *in the working rules.)*

### Tasks

- [x] Decisions brief and CLI mockups reviewed and decided (`Phase 2 (1/4)`): ADRs 0002
  and 0006–0011.
- [x] Pick the CLI library and record it. A draft is in
  [ADR-0002](decisions/0002-cli-library.md) (recommends Click).
- [x] `generators.py`: `@generator` decorator, registry, discovery from built-ins, the
  `joinwright.generators` entry point group, and project-local `.joinwright/generators/*.py`.
  Decide whether project-local generators need an opt-in (open question in design §15).
- [x] `options.py`: options dataclass → CLI options, with validation and helpful errors for
  unsupported field types.
- [x] `cli.py`: `list`, `show`, `run` (with `--dry-run`, `--project`), exit codes per
  [design §11](design.md#11-cli), errors without tracebacks
  unless `--debug`, colored diff only on a TTY.
- [x] `formatting.py`: optional formatter hook. Decide default behavior (open question in
  design §15) and record it.
- [x] One small **built-in example generator** that only uses file ops (e.g. `license` that
  renders a LICENSE file, or `readme-section`), to demo the flow.
- [x] **Showcase:** create `docs/showcase.md`, `examples/showcase/` fixture project(s), and
  `scripts/update_showcase.py` with `--check`. Add the check to CI. First examples:
  `joinwright list`, `joinwright show <gen>`, `joinwright run <gen> --dry-run`, a real run,
  and a re-run with no changes.
- [x] **Say what `--no-local` doesn't cover** (from the discussion after #7): it runs none
  of the *repository's* code, but generators from installed packages (`joinwright.generators`
  entry points) still load, since they come from the environment. State this in ADR-0009,
  design §10, the `--no-local` help text and wherever the showcase or README mentions
  `--no-local`, so it isn't read as "run nothing third-party".

### Tests

- CLI tests for every command and exit code, option parsing for each supported type,
  discovery from all three sources (entry points via a test-installed dummy distribution
  or by monkeypatching the entry point lookup), clash warnings.

### Done when

- The showcase document shows a real dry run and run, generated by the script, and CI
  verifies it's current.

---

## Phase 3: Python edit backend

**Goal:** generators can safely edit existing Python files.

### Checkpoints

This phase is over ~1,500 lines, so it's split into three PRs, each stopping for review
(see *How phases are run after Phase 2*):

1. `Phase 3 (1/3)`: edit backends (protocol, registry, entry points), validation in the
   engine, formatting of edited files, libcst, and `AddImport`.
2. `Phase 3 (2/3)`: anchors, `AppendToList` and `InsertInto`, with the candidate lists in
   error messages.
3. `Phase 3 (3/3)`: an example generator that edits an existing file, the showcase, and
   diffs of `\r\n` files (see the Phase 3 notes).

### Tasks

- [x] `backends/base.py`: `EditBackend` protocol and extension-based registry (design §8),
  with the `joinwright.backends` entry point group. *(1/3, ADR-0014)*
- [x] `anchors.py`: `Module`, `Class(name)`, `Function(name)` (including methods via
  `Class("A").function("b")` or similar), `Variable(name)`, `AfterStatement(code)`,
  `BeforeStatement(code)`. Statement matching compares normalized code, not raw text.
  *(2/3, ADR-0015: one `Statement(code)` anchor with `position="before"`/`"after"`
  instead of the last two)*
- [x] `ops/python.py` + `backends/python_cst.py`: `AddImport`. Decide and document the
  "already imported" rules (design §15). *(1/3, ADR-0013)*
- [x] `ops/python.py` + `backends/python_cst.py`: `AppendToList`, `InsertInto`
  (positions: start/end of a body, before/after an anchor). *(2/3: in `ops/code.py`, shared
  across backends, ADR-0015)*
- [x] Validation: re-parse after every op; syntax errors in the *input* file produce a clear
  error before any op runs. *(1/3)*
- [x] Decide where formatting happens for edits to existing files (design §7, from Phase
  2). *(1/3, ADR-0012)*
- [x] Error messages for missing and ambiguous anchors list nearby candidates
  (e.g. "no class `Setings`; did you mean `Settings`?"). *(2/3)*
- [x] Update the built-in example or add a second one that edits an existing Python file.
  *(3/3: the showcase's project-local `route` generator, not a built-in; see the notes)*
- [x] Showcase: add an example that inserts into an existing file, showing comments and
  formatting are preserved. *(§8: started in (1/3), all three edits in (3/3))*
- [x] Diffs of `\r\n` files apply with `git apply` (carried over from Phase 1, see the
  notes). *(3/3)*

### Tests

- For every op: happy path, anchor missing, anchor ambiguous, already applied, comments and
  blank lines preserved, unusual formatting (parenthesized imports, trailing commas,
  decorators, nested classes, `async def`). Hypothesis tests that applying an op twice
  equals applying it once.

### Done when

- A generator can add an import and register something in an existing module, and the
  second run is a no-op.

---

## Phase 4: Manifest and regeneration safety

**Goal:** joinwright remembers what it wrote and refuses to clobber hand edits.

Starts with a decisions brief and mockups, and no code (see *How phases are run after
Phase 2*).

### Checkpoints

This phase is over ~1,500 lines, so it's split into three PRs, each stopping for review and
each under ~1,500 lines:

1. `Phase 4 (1/3)`: the decisions brief and mockups, no code; the decisions become
   ADRs 0016–0018 and design §9.
2. `Phase 4 (2/3)`: `manifest.py` (format, run keys, reading, writing, hashing),
   generated files F1–F8 in the engine, the three flags, removal and stale marks,
   `HandEditError` with the reformatting message (`EditBackend.equivalent`), and the new
   `run()` parameters and `Result` fields.
3. `Phase 4 (3/4)`: edit records (`[[edits]]`, anchor and op serialization) and edits
   E1–E6.
4. `Phase 4 (4/4)`: `joinwright status`, and the showcase, which replaces the mockups.

The phase was planned as three PRs; the third was split in two to stay under ~1,500
lines (see the notes), so the first two are labeled `(1/3)` and `(2/3)`.

### Tasks

- [x] Settle the manifest format (design §9) and record it in an ADR. It must be versioned,
  human-readable, and stable under re-runs (deterministic ordering, no timestamps that
  change every run). *(1/3, ADR-0016)*
- [x] `manifest.py`: read/write, hashing (normalize line endings before hashing), snippet
  identity that survives reformatting of surrounding code (design §15). *(2/3: files, run
  keys, hashing; 3/4: edit records; identity decided in ADR-0016)*
- [x] Engine: apply the decision table in design §9; add `--overwrite`, `--keep`,
  `--restore`. *(2/3: files F1–F8 and the flags; 3/4: edits E1–E6; ADR-0017)*
- [x] CLI: `joinwright status` showing generated files, hand-edited ones and missing ones.
  *(4/4, ADR-0018)*
- [x] Showcase: hand-edit a generated file, show `status` and the blocked re-run, then
  `--keep` and `--overwrite`. *(4/4: showcase §9, also a removed edit and `--restore`)*

### Tests

- Every row of the decision table, manifest round-trip, deterministic output, a corrupt or
  future-version manifest produces a clear error, hashes are stable across `\r\n` / `\n`.

### Done when

- Re-running a generator after a hand edit stops with exit code 3 and explains what changed.

---

## Phase 5: Config backends and marked regions

**Goal:** generators can edit `pyproject.toml`, `package.json`, YAML files and any text file
with marked regions.

### Tasks

- [x] `ops/config.py`: `SetKey`, `AppendToArray` (deduplicating), maybe `RemoveKey` if needed.
  *(1/3, ADR-0019; `RemoveKey` wasn't needed, see Notes)*
- [x] Backends: TOML (tomlkit, core), JSON (stdlib; preserve indentation and key order),
  YAML (ruamel.yaml, optional extra `yaml` with a clear error if not installed).
  *(1/3: TOML; 2/3: JSON and YAML, ADR-0020)*
- [x] `ReplaceRegion` with marker comments for any text file, using comment syntax by
  extension and a fallback setting. *(3/3, ADR-0021: the fallback is the op's `comment=`)*
- [x] Manifest support for config edits and regions. *(1/3: config edits; 3/3: regions)*
- [x] Showcase: adding a dependency to `pyproject.toml` and a script to `package.json`.
  *(1/3: `pyproject.toml`; 2/3: `package.json` and a CI workflow; 3/3: a README region;
  showcase §9)*

### Tests

- Comment and order preservation for each format, nested key paths, type conflicts
  (setting a key under a value that isn't a table), the YAML extra missing.

### Done when

- One plan can touch Python, TOML and JSON files and produce a single diff.

### Notes

- **Split into three PRs**, planned up front because the phase is well over the ~1,500-line
  guideline:
  - **(1/3)** the config ops (`SetKey`, `AppendToArray`), what config backends share, the
    TOML backend (tomlkit), manifest records for config edits, and the `pyproject.toml`
    showcase. [ADR-0019](decisions/0019-config-ops.md).
  - **(2/3)** the JSON and YAML backends (`ruamel.yaml` as the extra `yaml`), and the
    `package.json` showcase.
  - **(3/3)** `ReplaceRegion` with marked regions for any text file, its manifest records,
    and the "one plan, one diff" test across Python, TOML and JSON.
- **`SetKey` conflicts with a different value** instead of overwriting it, unless
  `replace=True`, like `InsertInto` with a definition. The plan didn't say; this is the
  judgment call in ADR-0019 (Proposed).
- **The manifest gained a `key` field** for config edits, with the value as JSON in
  `code`. Optional, so manifests written by (4/4) still read; `version` stays `1`.
- **`RemoveKey` wasn't needed**: no op or re-run removes anything yet. It's on the roadmap
  with dependency-aware ops.
- **Every config edit is checked as data** after it's made (ADR-0019): building the TOML
  backend found a tomlkit layout case where a new section took in the keys after it.
- **Review of #16:** the hand-edit list and `--keep`'s warning name a `SetKey` by its key
  alone, since neither the recorded value nor the new one is the user's; dict values are
  recorded with sorted keys; a replaced section keeps its blank line; an empty multi-line
  array gets a trailing comma; strings follow the literal quotes of their neighbors.
  ADR-0019 Accepted.
- **(2/3): JSON is written back by splicing, not with `json.dumps`** as the task says.
  The standard library still parses it, but `json.dumps` writes every array over several
  lines and escapes non-ASCII, so an edit would reformat most hand- or Prettier-formatted
  files. A small parser finds where values are, and only changed values are rewritten
  (ADR-0020).
- **(2/3): YAML carries over only the edit's lines.** ruamel.yaml re-indents whole files,
  and no one setting reproduces files that indent sequences two ways (mkdocs). The file
  is written before and after the edit, and the lines that differ are placed into the
  file as it was, trying each indentation the file uses (ADR-0020).
- **(2/3) review:** a YAML edit that can't be carried over is a `ConflictError`, not a
  file written as ruamel.yaml writes it, so lines a plan doesn't touch never change. An
  edit through a value anchored and used elsewhere, or merged in with `<<`, is a conflict
  naming the anchor instead of the data check's "bug" error. Custom tags (`!Ref`) no
  longer crash the data check. New lines go before a comment that heads the next key
  (`# Deploy`), not after it. ADR-0020 Accepted.
- **(2/3): the "one plan, one diff" test is here,** across Python, TOML, JSON and YAML,
  since it needs only these backends; (3/3) adds a marked region to it.
- **(3/3): regions decisions the plan left open** (ADR-0021, Proposed): a missing region
  is added at the end or start of the file, not an error; an empty region is filled, and
  other content is a conflict unless `replace=True`, so the manifest can tell a hand edit
  from a removal; markers are found in any comment style.
- **(3/3): "a fallback setting" is an argument, `comment=`, not a project setting.** The
  generator knows the file it writes; a setting would have to reach a backend, which only
  sees text. JSON can't have regions.
- **(3/3): the registry gained backends for every file** (`extensions = ("*",)`), asked
  after the file type's, and the engine now checks an edited file with its type's backend
  as well as the one that edited it, so a region that breaks a Python file is caught.
- **(3/3) review:** that check is "don't make it worse": for a file only a region edits,
  the type's backend checks the result only if the file parsed before and the backend
  loads, so templates (Helm, cookiecutter) and `.yml` files without the `yaml` extra can
  have regions. The op's docstring says marker text inside a string counts. ADR-0021
  Accepted.

---

## Phase 6: First real generator

**Goal:** prove the design on a realistic generator and fix what it reveals.

The maintainer writes a generator in this phase (see *How phases are run after Phase 2*).

### Tasks

- [x] Build a **FastAPI router generator** as an example package under `examples/`
  (not in the core package): renders a router module and a test, adds the import and
  `include_router` call to `app/main.py`, and adds `fastapi` to `pyproject.toml`
  dependencies if missing. Include a small sample FastAPI app as its fixture.
- [x] It's packaged as a separate distribution in the repo (e.g. `examples/joinwright-fastapi`
  with its own `pyproject.toml`, part of a uv workspace) and registered via the entry point,
  to exercise discovery as a third party would.
- [x] Fix any friction found in the core API. Record significant API changes in ADRs.
- [x] Showcase: the full flow — dry run, apply, run the generated tests, hand edit, re-run.

### Tests

- End-to-end tests that run the generator against the sample app and then run the sample
  app's own tests (in a subprocess) to prove the output works.

### Done when

- The generated code passes its own tests and ruff, and a second run is a no-op.

### Notes

- **Set up first, generator second.** The package skeleton, workspace, sample app and
  end-to-end tests come first; the tests are the generator's specification, marked as
  strict expected failures. The maintainer writes the generator and removes the marks.
- **The example is installed in the development environment** (a uv workspace member in the
  `dev` group), so `uv sync` and `uv run pytest` cover it with no extra steps. The core
  tests hide it, and `joinwright list` in the showcase now shows a generator from an
  installed package.
- **The maintainer wrote the generator** and both templates. The two things that got in the
  way are below.
- **Friction: "add this dependency if it's missing".** With `AppendToArray`, a generator
  had to look for the package itself, and one that left the op out when it was there got a
  "no longer generated" warning on its second run, about the entry its first run added.
  Avoiding both took a 12-line helper. Now it's an op, `AddDependency`
  ([ADR-0022](decisions/0022-add-dependency.md)).
- **Review of #19:** the sample app sorts imports with `[tool.joinwright.format]`, since
  `AddImport` doesn't (ADR-0013) and the app's ruff checks it; `AddDependency` is left out
  with a warning where it would make `pyproject.toml` invalid (`NotApplicableError`),
  takes over records of `AppendToArray`, and is named by package in messages; conflicts
  `--overwrite` can't replace no longer offer it, for any op; warnings about edits no
  longer generated come in a fixed order; the generator checks `--name`. ADR-0022
  Accepted.
- **Friction: finding the right op.** There's no overview of which op does what; an op
  table is now part of the Phase 7 authoring guide.
- **`httpx2`, not `httpx`,** in the sample app and the dev group: starlette's test client
  deprecates `httpx`.
- **Showcase sessions can run in a project outside `examples/showcase/`,** by its path, so
  the sample app isn't duplicated.

---

## Phase 7: Generator authoring experience

**Goal:** writing, testing and publishing a generator is easy for someone who isn't us.

Starts with a decisions brief and mockups, and no code; the maintainer writes a generator
with the new tools (see *How phases are run after Phase 2*).

### Checkpoints

Four PRs, each stopping for review:

1. `Phase 7 (1/4)`: the decisions brief and mockups, no code; the decisions become ADRs
   0023–0025 and design updates.
2. `Phase 7 (2/4)`: `joinwright.testing`, and joinwright's own tests moved to it where it fits.
3. `Phase 7 (3/4)`: `CreateOnce`, `joinwright new-generator`, and their showcase sections.
4. `Phase 7 (4/4)`: `docs/authoring.md` and its CI check. The maintainer then writes the `adr`
   generator on that branch by following the guide, and the guide is fixed where it falls short.

### Tasks

- [x] Decisions brief and mockups reviewed and decided. *(1/4: ADRs 0023–0025)*
- [x] `joinwright.testing`: fixtures for temporary projects, a helper that runs a generator
  and returns the diff and files, snapshot assertion helpers, and an idempotency assertion.
  Use it in joinwright's own tests where it fits (dogfooding). *(ADR-0023: a `Project` class
  instead of fixtures)*
- [x] Turn off Hypothesis's time limit per example (`deadline=None`, in a profile in
  `tests/conftest.py`). On a busy machine it fails property tests at random: in `(1/4)`, an
  example took 337 ms, over the limit of 200, and 2 ms when tried again. *(2/4)*
- [x] `joinwright new-generator <name>`: scaffolds a project-local generator with a template
  and a test — itself implemented as a joinwright generator. *(ADR-0025)*
- [x] `ops.CreateOnce` for files that are only a starting point, with the tests listed in
  ADR-0024. *(Asked for in the review of #20.)* Also from that review:
  - a file that isn't UTF-8 is left alone too (`Workspace.exists` and `read` raise
    `WorkspaceError` for one), with a test;
  - `CreateOnce` and another op creating the same path in one plan: say what happens in ADR-0024.
    The mistake is in the plan, so the error should be "the plan already creates the file", not
    a conflict that suggests `--overwrite`.
- [x] `new-generator`'s "Try it with" line quotes the `--project` path when it has a space.
  *(From the review of #20.)*
- [x] Tests for scaffolded tests in projects whose own pytest setup would break them: a coverage
  gate, `addopts` for a plugin that isn't installed, and a root `conftest.py` that imports
  something missing. *(From the review of #20.)*
- [x] `docs/authoring.md`: guide to writing, testing and publishing a generator, using the
  FastAPI example.
  Include a "what do I use?" table near the top, from what a generator should do (create a
  file, add an import, register something, add a dependency, ...) to the op for it, covering
  every op. *(Asked for by the maintainer in Phase 6: finding the right op was the first
  thing that got in the way of writing a generator.)*
  Also explain that ops run in order, and when it matters: an `AddDependency` before the
  `SetKey` that creates `[project]` is left out with a warning on the first run and added on
  the second; after it, one run does both. *(From the review of #19.)*
  One page: the table, a tutorial that builds a small `route` generator from the scaffold, then
  reference sections (the outline was in the mockups, deleted in `(4/4)`). Also explain what makes a
  second run change something, how to run `.joinwright/tests` in CI, and that YAML needs the
  `yaml` extra; link ADR-0014 for a package's own ops. Say that a deleted `CreateOnce` file is
  created again, unlike other generated files, so a generator that also makes other changes
  brings back a starter file someone deleted on purpose. *(From the review of #20.)*
  Say how to run the scaffolded tests until 0.1.0 is published: the 0.0.1 on PyPI is a
  placeholder without `joinwright.testing`, so `uvx --with joinwright` can't work yet. *(From
  the review of #23.)*
- [x] Check the guide's code and output in CI: `scripts/update_showcase.py` handles more than one
  document, and fills code blocks from files under `examples/`.
- [x] Maintainer: write `adr`, a project-local generator for this repository's decision records.
- [x] Showcase: scaffolding a new generator and running it.

### Done when

- Following `docs/authoring.md` from scratch produces a working, tested generator.

### Notes

- **`(1/4)` decisions brief and mockups**, no code, as agreed after #8. The maintainer accepted
  every recommendation (D1–D9) and asked for three changes, now in the ADRs: `CreateOnce`, since
  `adr` has the problem the brief had only solved for `new-generator`; a `pytest.ini` next to
  scaffolded tests; and `Project` putting the environment's tools on `PATH`. The brief was
  deleted in that PR; `docs/proposals/phase-7-mockups.md` stayed as the spec until the showcase
  and `docs/authoring.md` replaced it in `(4/4)`, which deleted it.
- **ADR-0024 (`CreateOnce`) Accepted** in review: an op around `CreateFile` or `Render`, a deleted
  file is created again, and a file that's there for another reason is left alone.
- **`(2/4)` `joinwright.testing`.** The `license` and `fastapi-router` tests use `Project`, and
  every snapshot is compared with `assert_snapshot`, which replaces the `snapshot` fixture from
  Phase 1. Small additions to ADR-0023: `generators_from` must have a `.joinwright/generators`
  directory, and `python()` has a `timeout=`. The showcase gets no section yet: it comes with
  the scaffolded tests in `(3/4)`.
- **`(2/4)` review fixes (#21):** `assert_idempotent` says when it's the second run that fails;
  `read` and `write` don't follow links out of the project; and
  `JOINWRIGHT_UPDATE_SNAPSHOTS` doesn't reach the project's own tests through `python()`.
- **`(3/4)` `CreateOnce` and `new-generator`.** Settled while implementing: a file in `CreateOnce`
  that another op in the plan creates as well is a `PlanError` before anything runs, whether or
  not the file exists (ADR-0024). `new-generator` is an unlisted generator in
  `joinwright/_new_generator/`, run without the manifest. Showcase §12 shows the scaffold, its
  tests, an idempotency failure and `CreateOnce`; "From Python" is now §13.
- **`(3/4)` review (#23):** ADR-0024 now says what the code does with a deleted file that any run
  has recorded: it stays deleted. When a file is in the way, `new-generator` suggests another
  name instead of deleting it.
- **`(4/4)` the authoring guide.** The tutorial builds the showcase's own `route` generator (in
  `examples/showcase/editing/`, now with the tests the scaffold starts), so the guide and
  showcase §8 share one example. A block after a `<!-- file: ... -->` marker is filled in from
  `examples/`, and a marker without a block is an error, so none goes stale unnoticed.
  `tests/test_authoring_guide.py` checks that the table has every op and that the scaffold is what
  the tutorial starts from. The mockups are deleted.
- **Found while writing it:** a plan that inserts a function and then edits it with another op
  stops with a hand edit on its second run: the engine compares the whole function with the one
  it recorded. The review (#24) found the same with tables, lists, classes and variables, and
  that the guide's advice on `SetKey` before `AddDependency` led to it. The guide now says not to
  edit what an earlier op inserted or set; the fix is a Phase 9 task.
- **`(4/4)` review (#24), also:** any HTML comment directly above a code block that isn't a valid
  marker is an error in `scripts/update_showcase.py`, so a misspelled one can't go unnoticed. An
  import that rebinds a name the file already imports is on the roadmap.
- **`adr`, written by the maintainer** by following the guide, with its tests in
  `.joinwright/tests`, which CI runs. What the guide lacked, now in it: why the scaffold's tests
  fail once a generator edits files; tests that start from existing files; a way to find the
  numbered files example, which now returns the number, so a template can use it too; that
  `CreateOnce` alone creates no manifest; properties on options; and when to use a snapshot.

---

## Phase 8: TypeScript backend

**Goal:** validate that the op/backend abstraction works beyond Python, before many
generators depend on it.

### Checkpoints

Two PRs, each stopping for review:

1. `Phase 8 (1/2)`: tree-sitter, the `typescript` extra, and `AddImport` (ADR-0026).
2. `Phase 8 (2/2)`: anchors, `InsertInto`, `AppendToList`, the showcase, and what the abstraction
   got right and wrong.

### Tasks

- [x] Generic tree-sitter backend: ~~anchor lookup with queries~~, byte-offset splicing,
  re-parse validation. *(No queries were needed; what's generic is smaller than planned, see
  ADR-0027.)*
- [x] TypeScript support for `AddImport`, `AppendToList` (array literals) and `InsertInto`
  (class/function bodies), in an optional extra `typescript`.
- [x] Write up in an ADR what the abstraction got right and wrong. If ops need to change
  shape, change them now and update the Python backend. *(ADR-0027. No op changed shape.)*
- [x] Showcase: editing a TypeScript file.

### Done when

- The same `AddImport` op works on `.py` and `.ts` files, with backend-specific behavior
  covered by tests.

### Notes

- **`(1/2)` `AddImport` on TypeScript.** The plan and ADR-0015 disagreed on whether `AddImport` is
  shared; ADR-0026 decided that it is. Python's naming rules moved out of the way: the op checks
  them only for Python files. For `(2/2)`'s write-up, what the shared parts got wrong so far:
  the op knew Python's rules, edits were shown in Python's syntax, and hand-edit errors
  suggested `--overwrite` for edits that can't replace anything.
- Imports needed no tree-sitter queries: walking the file's top-level nodes is enough.
- Each result was also checked once with the TypeScript compiler (5.9), on 3,900 random files
  and imports. That isn't in CI, which has no Node.
- **`(1/2)` review (#25):** names the file declares are conflicts, by TypeScript's own rule (compared
  with `tsc` for 14 kinds of declaration and 4 of import); one op can't import a name twice; the
  type `string` was taken for a string when choosing quotes; multi-line pragmas stay on top;
  exports show whether a file uses semicolons; and `import{ a }` gets its space. Also tried on
  4,200 real files from `node_modules`. ADR-0026 lists the syntax the grammar can't read.
  The second review found that exported variables, namespaces, interfaces and types clash with more
  imports; ADR-0026's table has them. Two nits from its approval are in `(2/2)`: ADR-0026 now says
  that a pragma in the middle of a line isn't recognized. The other, that `* as x` next to
  `export default interface x {}` should be accepted, doesn't hold: `tsc` 6.0.3 rejects it (TS2652),
  so it stays a conflict.
- **`(2/2)` Anchors, `InsertInto` and `AppendToList` on TypeScript** (ADR-0027). The ops and anchors
  didn't have to change. The TypeScript backend is now split like Python's: `_typescript_syntax.py`,
  `_typescript_imports.py` (moved from `typescript.py`) and `_typescript_code.py`. The errors for
  anchors moved out of the Python backend into `_anchors.py`.
- Trying random insertions in about 3,300 real files found what the tests hadn't: code after
  `export default function () {}` without a semicolon was read as part of it. The results were also
  compared with the TypeScript compiler's parser. Like `(1/2)`'s, that isn't in CI.
- **`(2/2)` review (#26):** all in code without semicolons or after Prettier. A braceless `if`, `else`
  or loop that ends in `}` gets its `;`; a `;` that starts a line stays with that line, also below a
  new import; and quotes around names of members, `new A` and the way numbers are written don't count
  when code is compared. Parameters' names are checked too. The earlier check only stripped
  semicolons, which doesn't produce lines that start with one; it now formats the files with
  Prettier.

---

## Phase 9: Hardening and 0.1.0

**Goal:** a first release people can try.

### Checkpoints

Three PRs and a small one for a fix, each stopping for review:

1. `Phase 9 (1/3)`: plans that change their own edits (ADR-0028), and the error-message pass.
   Then, on its own, the fix for comments below a replaced YAML or TOML value.
2. `Phase 9 (2/3)`: the public API review, and an ADR with the 0.x stability promise.
3. `Phase 9 (3/3)`: the docs pass, version 0.1.0 and the release steps.

### Tasks

- [x] Review the public API: anything not meant to be public moves behind `_`-prefixed
  modules. Record the 0.x stability promise in an ADR. *(2/3, ADR-0029)*
- [x] Error-message pass: run through common mistakes and make sure each message says what
  to do. One that doesn't: a path with a name too long for the file system ends in a traceback
  (`OSError` from `Workspace.has_file`). *(Found by trying `adr` in Phase 7 (4/4). Fixed in 1/3)*
- [x] Fix plans where an op edits what an earlier op in the same plan inserted or set. The engine
  takes the plan's own edit for a hand edit. Either make the second run change nothing, or reject
  the plan on the first run. Test each case with `assert_idempotent`, and update *Order* in
  `docs/authoring.md`. *(Found in Phase 7 (4/4) and its review, #24. Rejected on the first run, 1/3:
  ADR-0028)* On the second run:
  - `HandEditError`: `InsertInto` of a function or class, then an op that edits inside it;
    `SetKey` of a table, then `AddDependency`, `AppendToArray` or `SetKey` in it; `SetKey` of a
    list (`[]` too), then `AddDependency` or `AppendToArray` to it, in any config format;
    `ReplaceRegion`, then an op that edits inside the region. For the `SetKey` cases, following
    the hint loses data: `--overwrite` removes the dependency, and later runs leave it out as
    removed by hand.
  - A wrong warning: `InsertInto` of `P = []`, then `AppendToList` to `P`, warns that `P = []` was
    removed by hand, and `--restore` then fails because `P` is defined twice.
- [x] Docs pass: README quickstart, design doc fully settled, authoring guide, showcase
  complete. Decide whether to add a docs site (roadmap item) or stay with Markdown. *(3/3. The docs
  stay Markdown for 0.1.0; the roadmap says why)*
- [x] Replacing a YAML mapping or list, or a TOML `[table]`, with `SetKey` must change only the lines of
  the old value. It deletes the blank line and comments below it, though ADR-0020 says they belong to
  the next key, and also the `BEGIN` marker of a region there, which `--overwrite` can't repair. In
  YAML a generator's new version is enough, without `replace=True`. Test a YAML mapping, a YAML list
  and a TOML table, each followed by a comment, by a region, and by both, with a value that changes
  between runs. *(Found in the review of #27; older than it. Fixed in a small PR of its own:
  ADR-0020)*
- [x] Update the README to match the code: what's supported today, installation with the `yaml` and
  `typescript` extras, `new-generator`, `joinwright.testing` and the authoring guide. *(Asked for by
  the maintainer during #27; 3/3)*
- [x] Add relevant badges to the README, e.g. CI, PyPI version, Python versions and license. *(Asked
  for by the maintainer during #27; 3/3)*
- [x] Set the version to `0.1.0` and move `## Unreleased` in `CHANGELOG.md` to `## 0.1.0`.
- [x] In the PR description, list the release steps from `RELEASING.md` for the maintainer.
  **Don't tag or release.** After the maintainer publishes, the PyPI provenance for the
  0.1.0 files should show environment `pypi` (a pending check from the 0.0.1 setup); note
  this in the PR so the maintainer can verify it.

### Done when

- The maintainer can follow `RELEASING.md` to publish 0.1.0 with no code changes needed.

### Notes

- **`(1/3)` plans that change their own edits** are rejected on the first run (ADR-0028). Each case
  listed above is a test in `tests/test_own_edits.py`, and the showcase's §6 has one.
- **`(1/3)` review (#27):** edits next to a region went inside it, which made the new error blame the
  generator, and with two generators lost code. They now stay out (ADR-0021), in config files too. An
  `AddDependency` that comes too early and setting the same thing twice have errors of their own. The
  check of a function's arguments can't fail because of its annotations on Python 3.14. `sys.exit()`
  is caught in options classes, templates, edit backends and, as a last resort, by the command line.
  Found on the way: an error inside a template expression, such as `1 + "a"`, ended in a traceback.
- **Comments below a replaced value (between 1/3 and 2/3):** a temporary key or table below the old
  value keeps them (ADR-0020). Tried on 100,000 random TOML files and 10,000 YAML files. A YAML
  scalar had a milder form of the bug: replaced by a list, the comment below it went between the key
  and the list.
- **`(2/3)` public API:** six public modules, pinned in `tests/test_public_api.py`; every other module
  starts with `_` (ADR-0029). The manifest's records depend on the names of joinwright's own modules,
  so a manifest with every op and anchor was compared before and after the renames: no difference.
  Earlier notes and ADRs use the old module names.
- **`(2/3)` review (#29):** the promise now names its exception, the extras, the `templates/` folder,
  and two more changes that break things: a named parameter on `ops.Render`, and a manifest field
  without a new `version`. Public parameters, defaults and fields are pinned in a snapshot too.
- **`(3/3)` docs and version:** the README shows a real generator and its output, which
  `scripts/update_showcase.py` now keeps current too. Its links are full URLs, since PyPI shows it as
  well (`tests/test_readme.py`). The package has classifiers, which the Python versions badge reads.
  The changelog's entry for 0.1.0 was rewritten: it described each change as it was made, but nobody
  had the versions in between. The details are in the ADRs.
- **Known limit:** if a region holds only part of a statement (`if x:` between the markers and its body
  below them), code for the start of the file still goes inside it. *(Found in the review of #27)*
- **Known limit:** in TypeScript without semicolons, an import can't be added directly above a line
  that starts with a backtick. The parser doesn't read that as two statements, so it stops with an
  error and writes nothing.
- **`(1/3)` error-message pass:** about 60 common mistakes were run through the command line. The ones
  whose message didn't help are fixed and have tests. The worst were silent: `sys.exit(3)` in a
  generator ended joinwright with no message and the exit code for a conflict, and one in a
  generator's file did the same to `joinwright list`.
- **Two nits from the approval of #26** are in `(1/3)`: a paragraph of ADR-0027 that had lost a word,
  and reading a TypeScript file took quadratic time in its number of statements (32,000 now take
  0.2 s).

---

## Phase 10: Re-running a generator as a project changes

**Goal:** you can change a generator's options, or upgrade the generator, and run it again without
fighting its own earlier output. Hand edits are still never replaced without a flag.

It comes from using 0.1.0 for a real generator, `project-kit`, with about 20 options, most of them
on/off features. Six gaps came up. This phase has the first two and the missing warning of the
sixth; the rest are on the [roadmap](roadmap.md).

Started with a decisions brief, and no code. The answers are
[ADR-0030](decisions/0030-changing-the-options-of-an-earlier-run.md) (changing an option) and
[ADR-0031](decisions/0031-repeating-the-recorded-runs.md) (`regenerate`). The mockups were replaced by
showcase §15 in (3/3).

### Checkpoints

Three PRs, each stopping for review:

1. `Phase 10 (1/3)`: the brief, the mockups and the roadmap, no code. The decisions become ADRs.
2. `Phase 10 (2/3)`: changing an option.
3. `Phase 10 (3/3)`: `joinwright regenerate` and `joinwright forget`, the authoring guide and the
   showcase. Merged after a trial on `project-kit`.

### Tasks

Changing an option (2/3, ADR-0030):

- [x] `@generator(..., identity=...)`: which options make a separate setup, checked when the
  generator loads. `new-generator` writes it.
- [x] A run takes over the entries of the recorded run it replaces, and ADR-0017's rules then apply:
  `SetKey`, `ReplaceRegion` and definitions are updated in place, and hand edits stop the run. Of
  several records for the same place, keep the one that matches the file.
- [x] Without `identity`, the conflict names the earlier run instead of saying joinwright didn't set
  the value, and says what to do whether this run replaces that one or is a setup of its own.
- [x] A value or block that two setups share follows the rules files have (F5). After `--overwrite`,
  the replaced run's record is dropped, so `status` doesn't say "changed by hand".
- [x] Without `identity`, if this run and another both hold a value and an upgrade changes it, the
  conflict message says what to do. *(2/3: `--overwrite`, then repeat the other run)*
- [x] Warn about options that were set before and that this run leaves out.
- [x] Warn about what the new options no longer make, and forget a marked entry once it's gone.

`regenerate` and `forget` (3/3, ADR-0031):

- [x] `joinwright regenerate [GENERATOR] [its flags]`, with `run`'s flags; options as recorded unless
  given.
- [x] The order of runs, all of them in memory and in one write, and one error listing every
  problem. A shared value stays with the run that holds it. With `--overwrite`, edits to a file that
  an earlier run replaced are made again.
- [x] `ctx.glob` also finds files that are only in memory, and `[tool.joinwright.format]` is read as
  the earlier runs leave it.
- [x] `joinwright forget`: drop a recorded run, or all of a generator's, without changing its files.
- [x] After `forget` drops the run that holds a shared value, the other run's conflict on that value
  has a clear message and a way out.
- [x] Define the order when two runs each edit a file the other one created. "Creators first" can't
  decide it.
- [x] Suggest `regenerate` where (2/3) couldn't yet: in the warning about options left out, the
  conflict without `identity`, and the one for a value that an upgrade changes and two runs hold.
- [x] Runs that can't be repeated: missing generators, options that changed, setups recorded twice,
  and runs with nothing left.
- [x] Name the other run when a generated file was changed by one that edits it.
- [x] The authoring guide: choosing the identity, what changing an option does with each op,
  `CreateOnce` for files that others edit, not changing the default of an option in `identity`, and
  what `regenerate` can't find or see. The showcase replaces the mockups.

### Tests

- The report's reproduction, start to end: on, off, on again, with and without removing `strict.txt`.
- Each op that edits, with an option that changes its value: recorded, changed by hand and removed,
  in Python, TypeScript, TOML, JSON and YAML.
- Two setups: neither changes what the other made without a warning, and a value they share follows
  ADR-0030, also with two generators.
- A manifest written by 0.1.0, kept as a test file, with one run and with two runs of the same setup.
- For runs that agree, `regenerate` gives the same result as repeating them by hand in the same
  order, also with a second generator that globs for the first one's new file.
- `regenerate` right after its runs changes nothing, the manifest included. Two setups that disagree
  about a file and a `SetKey`: run one, the other and the first again, with a `regenerate` after each,
  and once more after an upgrade.
- When one run fails, no file changes, the manifest included.
- Two runs without `identity` hold the same value and an upgrade changes it: the message, and that
  following it works.
- Two runs share a value and the one that holds it is forgotten: the other run's message, and that
  following it works.
- Two runs that each edit a file the other one created are repeated in the defined order, the same
  every time.
- Each case in ADR-0031's table of runs that can't be repeated. After `forget`, with the generator not
  installed, `regenerate` works again and only the manifest has changed.

### Done when

- An option of a generator can be turned on and off with no conflict and no flag, and a value changed
  by hand in between still stops the run.
- After a generator is upgraded, one command updates everything it made, with the options it had.
- Both work on a project made with 0.1.0, and the maintainer has tried them on `project-kit`.

### Notes

- **`(2/3)` changing an option:** a run takes over the records of the earlier runs of its setup before
  any op is applied, so ADR-0017's code needed few changes. The manifests in `tests/manifests/` were
  written by the published 0.1.0.
- **`(2/3)` messages don't mention `regenerate`**, which comes in (3/3). Until then they give steps
  that work now, and the mockups show the final wording.
- **`(2/3)` found on the way:** `status` ended in a traceback for a TOML, JSON or YAML file that
  doesn't parse and has a recorded edit. Fixed.
- **`(3/3)` `regenerate` and `forget`:** the runs share one workspace, and what they know about each other
  is a `Batch`. A run that left a value to its holder, or whose edits a later run wiped, is repeated once
  more at the end, so the result doesn't depend on which of the two came first.
- **`(3/3)` two runs that each edit a file the other one created:** the first in the manifest's order goes
  first (ADR-0031 has the rule now).
- **`(3/3)` added at the maintainer's request:** `--overwrite` names the run whose value, region or function
  it replaces. It does the same for a file of another generator, which it replaced without a word.
- **`(3/3)` "nothing changes right after the runs" has two exceptions**, both from ADR-0031: a run that
  wants what another holder's value already is gets recorded with it, and a value whose holder stopped
  making it goes to the run that still wants it. Each happens once. Randomized runs (outside the
  repository) found no others.
- **Trial:** the maintainer tried it on `project-kit` before merging (3/3), and it passed. Both decisions
  for review in #33 were accepted as implemented.
- **Released as 0.2.0**, since a shared value that used to change hands silently is now a conflict
  (ADR-0030). The version and the changelog are in a PR of their own.
- **Known limit:** 0.1.0 with `--overwrite` left records of two runs for one value. If someone then
  changed the value by hand to exactly what the older run had set, it looks like joinwright's own, and
  is updated. The first run with `identity` leaves one record, so it can't happen after that.
- **Known limit:** in TypeScript, an `AddImport` whose module changes and whose name stays is a
  conflict, since one file can't import the name twice. That was so in 0.1.0 after an upgrade too.

---

## Phase 11: Cleaning up after generators, and checking them

**Goal:** after a generator changes, or an option is turned off, nothing it used to make is left
behind by accident, and CI can tell whether generated code is up to date. joinwright still never removes
what it didn't make, or what was changed by hand. The one exception is an
entry from before 0.3.0, which doesn't say what was there first.

It's the "regeneration you can trust" theme from the [roadmap](roadmap.md), without the 3-way merge.

Started with a decisions brief, and no code. The answers are
[ADR-0032](decisions/0032-removing-whats-no-longer-generated.md) (`prune`),
[ADR-0033](decisions/0033-recording-what-was-there-before-joinwright.md) (what was there before),
[ADR-0034](decisions/0034-when-a-changed-statement-replaces-the-old-one.md) (replacing statements),
[ADR-0035](decisions/0035-checks-for-ci-and-pre-commit.md) (the checks) and
[ADR-0036](decisions/0036-files-that-change-during-a-run.md) (files that change during a run). The
[showcase](showcase.md#16-removing-whats-no-longer-generated) shows the commands.

It's meant to be 0.3.0: an import can now be a conflict, and the manifest's version can go up, which only a
minor release may do. The 3-way merge gets a release of its own.

### Checkpoints

Nine PRs, each stopping for review. The first eight are merged:

1. `Phase 11 (1/4)`: the brief and the mockups, no code. The decisions become ADRs.
2. `Phase 11 (2/4)`: `joinwright prune`.
3. `Phase 11 (3/4)`: replacing a statement that changed.
4. `Phase 11 (4/4)`: the checks, the authoring guide and the showcase. Merged after a trial on
   `project-kit`.
5. `Phase 11 (fix)`: definitions that are updated above something they need. A small PR of its own, after
   `(4/4)` and before 0.3.0 is released.
   It's for Python only, since both languages together were too large for one PR.
6. `Phase 11 (fix, TypeScript)`: the same for TypeScript, with the part that both languages share from `(fix)`.
7. `Phase 11 (comments)`: comments that are dropped inside a definition, before 0.3.0 is released. The proposal came first,
   and the code for Python followed on the same branch.
8. `Phase 11 (comments, TypeScript)`: the same for TypeScript, with the part that both languages share from
   `(comments)`.
9. `Phase 11 (fix, packages)`: operations from installed packages are updated in place. The rule came first
   ([ADR-0038](decisions/0038-updating-a-packages-operations-in-place.md)), and the code followed on the same branch.

**0.3.0 waits** for the last one, which is [below](#before-030). Don't prepare, tag
or publish 0.3.0 until the maintainer says so.

### Tasks

`prune` (2/4, ADR-0032 and ADR-0033):

- [x] Record what was there before joinwright, whole or in part, with the manifest's `version = 2` only where
  it's needed. The mark stays when the value is updated, and dependencies don't get one. No warning when it's
  no longer generated, unless joinwright's version replaced it (`replaced`).
- [x] Edit backends can remove an edit, or some names or keys of it, as an optional method, in Python,
  TypeScript, TOML, JSON, YAML and regions. The comments of what's next to it stay.
- [x] The workspace can delete files, with the folders that become empty or have only `__pycache__` left.
- [x] `joinwright prune [PATH…] [--keep PATH] [--dry-run]`. It compares names, keys and files with every live
  record, this run's included, and leaves what one of them needs. Statements go before imports, and files
  last. What it leaves stays recorded, apart from dependencies and what has `replaced`.
- [x] `joinwright forget --prune [--dry-run]`: remove what a recorded run made, or with `--all` every run of a
  generator. `regenerate`'s message for a missing generator names it, and says what a plain `forget` gives up.
- [x] The warnings about what's no longer generated are one list, and name `prune`. An entry that a live one
  covers gets no warning.
- [x] A YAML anchor that loses its last use stays.

Replacing statements (3/4, ADR-0034):

- [x] A new statement, import or requirement replaces the old one if both are about the same thing, also when
  another setup has it, and in `regenerate`. Imports go name by name. Other arrays, lists and statements are
  added next to the old one, as before.
- [x] An import that changes what a name means is a conflict, with ADR-0034's exceptions. If another generator
  made the import that's there, the message names it.

Checks (4/4, ADR-0035 and ADR-0036):

- [x] `joinwright status --check`, `joinwright regenerate --check`, and a pre-commit hook.
- [x] Stop if a file changed on disk since it was read.
- [x] The authoring guide: what replaces what, what `prune` can't know, that it leaves what `--overwrite`
  replaced, and to look at `--dry-run` first in projects that used 0.1.0 or 0.2.0. The showcase replaces the
  mockups.

Definitions that are updated above something they need (its own PR, before 0.3.0):

- [x] Propose the rule as an addition to ADR-0034, before the code. It's
  [here](decisions/0034-when-a-changed-statement-replaces-the-old-one.md#a-definition-that-now-needs-something-below-it),
  and was accepted after two reviews.
- [x] A Python function or class is updated where it is, by its name. If its new version needs a name that's defined
  below it, such as `def g(n=LIMIT)`, the file fails when it runs; 0.2.0 does this too. The definition moves down if
  nothing in between stands in the way, and it's a conflict otherwise, since a run that stops is better than a file
  that fails later. Names used only inside a function's body don't count, or many ordinary functions would move for no
  reason. *(Found in the review of #38)*
- [x] The same for a TypeScript `const`, class or enum, such as `const lim = make(OPTIONS)`, in a PR of its own.
  Test there that names that only exist inside a function, a `catch` or a `for` don't count as names of the file.
  Tests, besides those for each row of the rule's tables:
  - following the hint with the exact line, another value and another style;
  - a new value in between for the definition's name and for a name it needs, and `del`;
  - a use through two functions, and through functions that call each other in a circle;
  - a function passed to `map`, to `max(key=…)` and to `default_factory`, with and without something in between, and
    one called on the spot;
  - several values, with and without a use in between, and each hint followed as it says.

Comments that are dropped inside a definition (its own PR, after the one above and before 0.3.0):

- [x] Propose what happens instead, before the code. It's
  [ADR-0037](decisions/0037-comments-that-someone-added-to-a-definition.md), accepted after two reviews.
- [x] Python: updating a function or class drops the comments that someone added inside it, without a word: hand edits are found by comparing the code, and comments don't count. Replacing a statement
  already refuses to lose them. *(Found while writing the rule in #40, confirmed in its review)*
- [x] Python: the generator's own comments, so that the manifest says what's in the file. That's one that changed without the
  code, which is written if the file's comments are still as recorded, and one above a definition or at the end of a
  statement's line. *(Found while writing the proposal)*
- [x] Python: `prune` and replacing a statement compare comments in the same way.
- [x] The changelog and the authoring guide, for Python.
- [x] All of that for TypeScript, in a PR of its own, as #40 and #41 were. Also the comment at the end of a `const`'s line,
  which was added again at each update, and a U+2028 in a comment above a statement, which was left behind when the
  statement was replaced or pruned.

  Tests, in Python and TypeScript, for a function, a class, a method and a `const`:
  - each place in ADR-0037's first table, and each row of its second;
  - `--keep`, `--overwrite`, `regenerate` and both `--check`s;
  - following the hint both ways, with a decorator, with a generator's comment above, and with a `# noqa` or
    `// @ts-expect-error`. The next run changes nothing;
  - markers of a region in a class: empty, with only a comment, and with code, and following the hint;
  - a comment above, for each row of ADR-0037's table, followed by `prune`;
  - a change of only comments: written, or left alone for each place where one isn't as recorded, with two setups, two
    generators and a statement, and `regenerate --check` before and after;
  - comments in JSX, and the names of the comments when the code was changed by hand too;
  - a comment that a formatter changed the spaces of, and a definition that two setups or two generators made;
  - a manifest that 0.2.0 wrote, also after a change of only a comment;
  - a next-line directive, `# pylint: disable-next=…` and `// eslint-disable-next-line`, for a definition and a statement;
  - the same change of the code by hand, with another comment from the generator, followed by another update.

#### Before 0.3.0

Operations from installed packages are updated in place (its own PR). 0.3.0 isn't prepared, tagged or published before that,
and only once the maintainer says so.

- [x] Propose the rule, before the code:
  [ADR-0038](decisions/0038-updating-a-packages-operations-in-place.md), accepted after one review.
- [x] A changed value of a package's operation replaces the old one, with the backend's `identity()` and `replace()`, or with
  `same_thing()` and `replace()`. Today the run stops, also with `--overwrite`, or both values are in the file.
- [x] A plan with two values for one identity fails, and two runs that each have a line keep their own. *(From the review of #45)*
- [x] `replace()` is checked: the new version has to be in the file afterwards.
- [x] `prune` and `forget --prune` load the installed backends first. Today they never remove a package's edit from the command
  line. *(Found while writing the proposal)*
- [x] `EditBackend`, the authoring guide and the changelog.

  Tests, with a small backend package, in each combination of the optional methods, and with an `apply()` that raises
  and one that adds a line:
  - with `identity()` and `replace()`, the same results as a `SetKey` in the same story: updated, changed by hand with
    and without `--overwrite` and `--keep`, removed, there before joinwright, turned off and on again;
  - two setups and two generators, with `--overwrite`, `regenerate` and its `--check`;
  - backends that define none or only some of the methods: as before;
  - `replace()` that refuses, and one that changes nothing;
  - manifests that 0.1.0 and 0.2.0 wrote, also with both lines in the file, followed by `prune`;
  - `prune` and `forget --prune` in a process of their own.

### Tests

- Each op in each language: made, no longer generated, pruned. Then the file is what it was before, apart
  from what ADR-0032 leaves, and running the generator again works without a flag.
- The same with a comment above, at the end of the line and below, and with a region next to it.
- `prune` never removes what's still needed or was there before, for imports, `SetKey` and files:
  - the same run narrows what it makes (`x, y` to `x`; `tool.x` to `tool.x.a`), and so do two setups that
    overlap;
  - the user had part of it, also when `--overwrite` replaced it;
  - an adopted value is updated, and then no longer generated;
  - another run's edit is in a file that's no longer generated, also if it was there already.
- A generator that goes from `from a import x` to `x, y` gives no warning about the first.
- `--overwrite` marks what no entry covered, but not joinwright's own file that was changed by hand. Something
  it replaced, and an adopted value that a run updated, are in the warning when they're no longer generated,
  and `prune` lists them once.
- A requirement isn't marked, whether `AddDependency` or `AppendToArray` found it.
- A statement and the import it uses, both no longer generated, go in one `prune`.
- Each reason for leaving something. What was changed by hand is listed again by the next `prune`, and
  turning the feature on again still works with `--keep`. After `prune --keep PATH` it isn't listed.
- Markers that the user placed stay, and the region is filled there again. A folder with only `__pycache__`
  left goes.
- `forget --prune` with the generator not installed, with values that another run shares, and with a file
  changed by hand. `regenerate` works afterwards.
- Manifests written by 0.1.0 and 0.2.0, also with entries that 0.2.0 added after 0.3.0 was used; and 0.2.0's
  message for `version = 2`. A project whose only adopted entries are dependencies stays at `version = 1`.
- Each row of ADR-0034's table, in Python and TypeScript where it applies: one, several at once, ambiguous,
  changed by hand, shared with another setup, and shared with another generator. `regenerate` twice
  changes nothing the second time.
- These don't replace: `add_middleware(Cors)` and `add_middleware(Metrics)`; `register(app, users)` and
  `register(app, billing)`; `add_middleware(cls=Cors)` and `add_middleware(cls=Metrics)`;
  `setup(debug=False)` and `setup(debug=True)`; the same `if` with `Cors` and then `Metrics` in it; `"E"` and
  `"B"` in an array, and the same in a list. `setup()` does become `setup(debug=True)`.
- A statement whose feature is turned off, and turned on again with a new version of it, is there once.
- Two generators make `from a import x`, and one changes to `from b import x`: a conflict naming the other.
- Imports that change a name's meaning, and each exception that isn't a conflict.
- `regenerate --check` fails for a changed file, and for something newly no longer generated until a run has
  noted it. `status --check`: each state, also changed by hand and no longer generated, which passes.
- Random plans: run, change the options, run, prune. Everything that wasn't joinwright's is still there.
- The pre-commit hook, installed by pre-commit from a checkout. It also runs for a commit that only deletes a
  generated file or only changes the manifest.
- A project file and the manifest, each changed during a run: nothing is written.
- Definitions that need a name from below (its own PR): moved, a conflict, and left alone when only the body uses
  the name, for a function, a class and a `const`. The file still runs afterwards.

### Done when

- Turning an option of a generator on, off and pruning leaves nothing of it, apart from what ADR-0032 names:
  what someone changed or still uses, what was there before, dependencies, empty tables, comments, and
  `CreateOnce` files, which aren't recorded.
- `prune` never removes what's still generated, or what was there before. The exception is what 0.1.0 or 0.2.0
  recorded, since those entries don't say what was there before.
- A setup that nobody wants any more can be removed with one command, also when its generator is gone.
- A generator can change a line it adds, and the project has that line once, if ADR-0034's table covers it.
- One command in CI fails if generated code is out of date.
- The maintainer has tried `prune`, replaced statements and the checks on `project-kit`, before (4/4) merges:
  an option off, `prune`, on again, and `regenerate --check` in the CI of a project made with it.

---

## Notes

Record deviations from this plan here, by phase, as they happen.

### Phase 0

- **uv project types changed.** The Phase 0 task originally said plain `uv init --app`
  creates a project without a build system (now reworded). In uv 0.13.10 it produces a packaged application (build
  system, `src/` layout, script), the same as `uv init --app --package`; the unpackaged
  layout now needs `uv init --app --no-package`. The conclusion is unchanged (keep the
  library, add a script), and [ADR-0001](decisions/0001-library-with-cli.md) now describes
  both variants.
- **`docs/decisions/` and `template.md` already existed** from the design PR, so that task
  was only a check. ADR-0001 is now Accepted; ADR-0002 still reflects reality and stays
  Proposed until Phase 2.
- **The placeholder CLI uses `argparse`**, so no runtime dependency is added before the CLI
  library is chosen in Phase 2.
- **Exit codes changed.** Design §11 reserved exit code `2` for "conflicts or hand edits
  blocked the run", but argparse and Click both exit with `2` on usage errors. Maintainer
  decision (PR #3 review): `2` stays the usage-error code and "blocked" moves to `3`. Design
  §11 and the Phase 4 *Done when* are updated. The placeholder CLI already exits with `2`
  on usage errors.
- **The coverage gate runs on every `uv run pytest`**, including runs of a single test
  file, which will then fail the gate. Use `uv run pytest --no-cov <path>` for partial runs
  (now in *Quality gates* above, and design §13).

### Phase 1

- **Where `Render` finds templates.** The plan didn't say. A `Plan` now takes an optional
  `templates=Templates.from_directory(...)` / `Templates.from_package(...)`;
  [ADR-0003](decisions/0003-templates-belong-to-the-plan.md) (Accepted in review). Phase 2's
  `@generator` should fill it in from the generator's `templates/` directory.
- **Jinja2 whitespace settings.** Besides the required `StrictUndefined` and
  `keep_trailing_newline`, templates use `trim_blocks`, `lstrip_blocks` and no autoescaping;
  [ADR-0004](decisions/0004-jinja-environment-settings.md) (Accepted in review).
- **Paths, text and writes** are recorded in
  [ADR-0005](decisions/0005-project-paths-text-and-writes.md) (Accepted): forward slashes
  only, symlinks resolved and kept inside the project, UTF-8 only, temp file + rename with
  cleanup on failure, permissions preserved.
- **Newline normalization treats `\r+\n` as one line ending.** A Hypothesis test found that
  replacing only `\r\n` isn't idempotent (`\r\r\n` → `\r\n`), which broke re-runs of a
  `CreateFile` whose content contained it.
- **`execute(..., dry_run)` has no default**, as written in the plan, so every caller
  chooses explicitly.
- **Not in this phase:** plan metadata (generator name, inputs hash) waits for Phases 2 and
  4; the engine handles `CreateFile`/`Render` directly until Phase 3 adds backends and
  validation; `Result` has no `warnings`/`conflicts` fields until something produces them.
- **Review fixes (PR #4):** the workspace now tracks files by real path, so a file reached
  directly and through an in-project symlink is one file (recorded in ADR-0005); diffs
  split lines on `\n` only, not on form feeds, a lone `\r`, U+2028 and the like.
- **Snapshot helper:** a small `snapshot` fixture in `tests/conftest.py`
  (`JOINWRIGHT_UPDATE_SNAPSHOTS=1` to update). Phase 7's `joinwright.testing` should replace
  it. `tests/` is now a package so tests can import the fixture's type.

### Phase 3

- **Process recorded first:** the maintainer's decision from the review of #8 is now under
  *How phases are run after Phase 2*, and the Phase 2 "(Open: …)" line points to it. The
  two showcase nits from that review are fixed: the `changelog` fixture's description now
  fits the 88-column table (the width stays, as a typical terminal), and
  `scripts/update_showcase.py` counts towards the coverage gate.
- **`(1/3)` backends and `AddImport`:** decisions in ADR-0012 (formatting edited files),
  ADR-0013 (`AddImport` rules) and ADR-0014 (edit backends), accepted in review.
- **Design §8's protocol changed slightly:** `validate(source, path)` takes the path, so
  its `ParseError` can name the file, and `name`/`extensions` are read-only properties, so
  a plain class attribute satisfies mypy. New errors: `ParseError` and `BackendError`.
- **Validation before any op runs** covers files that exist on disk; a file created
  earlier in the same plan is checked after each edit instead.
- **Syntax error positions** come from Python's own parser: libcst's are less precise (for
  `def f(:` it points at the next line). Valid Python that libcst can't parse gets its own
  message; none is known for libcst 1.9 on Python 3.13, so that path is tested with a stub.
- **libcst keeps a byte order mark only if asked:** the backend strips and restores it.
- **libcst is imported lazily**, only for plans with edits; importing it roughly doubles
  `joinwright`'s start-up time.
- **From review (#9):** a new `from __future__` import was added after other imports,
  where Python rejects it (libcst and `ast.parse` both accept it, so validation didn't
  catch it). It now always goes first, directly after the docstring; ADR-0013 says so.
  ADR-0014 now says "parses" means libcst's grammar, not the running interpreter's.
  ADR-0012, 0013 and 0014 are Accepted.
- **`(2/3)` anchors, `InsertInto`, `AppendToList`:** before starting, the maintainer chose
  shared anchors and code ops that each backend interprets (over Python-specific ones),
  and one `Statement` anchor with a position instead of `AfterStatement` and
  `BeforeStatement`. Recorded in ADR-0015, accepted in review.
- **Decided while implementing (ADR-0015):** definitions are found only directly in the
  module or `within` body, not in `if`/`try` blocks; `"start"` of a module is after its
  imports; a body of only `pass` is replaced; inserting a different definition of a name
  the body already defines is a `ConflictError`. New errors: `AnchorError`,
  `AnchorNotFoundError`, `AmbiguousAnchorError`.
- **Layout helpers moved** to `backends/_cst_layout.py`; anchors and the two ops for
  Python are in `backends/_python_code.py`. Appending to a comma-separated list is shared
  with `AddImport`, which fixed a case there too: a comment after the last name of a
  parenthesized import without a trailing comma now stays with that name.
- **Size:** `(2/3)` is about 1,850 changed lines, over the guideline; the maintainer chose
  to keep it in one PR rather than move `AppendToList` to `(3/3)`. About 125 of the lines
  are code moved between files.
- **From review (#10):** appending to an empty list whose brackets are on separate lines
  (`ROUTERS = [`, a placeholder comment, `]`) put the value against the closing bracket.
  It now goes on its own line, indented like the comment, with a trailing comma. A body of
  only `...` is now replaced like `pass`, and ADR-0015 says that code only partly present
  is inserted again in full. ADR-0015 is Accepted.
- **Showcase:** the `InsertInto` and `AppendToList` examples come in `(3/3)` with the
  example generator, as planned, to keep this PR smaller.
- **New runtime dependency:** `libcst` (already planned in design §14), which pulls in
  `pyyaml-ft` on Python 3.13.
- **The showcase's `rstrip`** of output lines also strips the single space of blank context
  lines in diffs, so a diff copied from the showcase may not apply. Unchanged; it only
  affects the document.
- **Carried over from the Phase 1 review: diffs of `\r\n` files.** Diffs are built from
  text already normalized to `\n`, so once Phase 3 modifies existing files, the diff of a
  `\r\n` file won't `git apply` cleanly. Either diff the bytes as they will be written
  (with `\r\n` endings), or keep the normalized diff and say so wherever `git apply` is
  mentioned. The `unified_diff` docstring and design §7.1 already state the limitation.
  *Done in `(3/3)`: diffs use the file's line ending (`FileChange.newline`), and a test
  applies a `\n` and a `\r\n` diff with `git apply`. ADR-0005 and design §7.1 updated.*
- **`(3/3)` example and showcase:** the example generator that edits existing files is
  the showcase's project-local `route` (in `examples/showcase/editing/`), not a new
  built-in: a built-in that edits Python files needs a real use (`license-header` is on
  the roadmap), and Phase 6 builds the realistic one. In one run it renders a module,
  adds the import, registers the router with `InsertInto` and adds the route to a smoke
  test's placeholder list with `AppendToList`. Showcase §8 shows the dry run, the run,
  the no-op re-run, a missing anchor and a syntax error.

### Phase 4

- **`(1/3)` decisions brief and mockups**, no code, as agreed after #8. The maintainer
  accepted most recommendations (D1–D9, Q1–Q3) and changed five, then accepted my
  refinements with three clarifications; the result is ADRs 0016–0018 and design §9. The
  brief was deleted in that PR; `docs/proposals/phase-4-mockups.md` stayed as the spec
  until the showcase replaces it in `(3/3)`. The changes to the brief:
  - **Run key** on every entry (generator and options, defaults left out, readable), and a
    `runs` list per file; runs of different generators share a file only while its
    content is identical. Used to warn once about entries a run no longer produces
    (`stale = true`), not to remove them. Options are committed, so not for secrets.
  - **Anchors as data** (`{ kind = "Variable", name = "ROUTES" }`, `within` nested,
    `position` recorded); package anchors and ops as `"module:ClassName"` dataclasses,
    checked before any op runs.
  - **Removals warned about once**, then marked `removed = true` by real runs; the mark
    clears when the file or line is back, or with `--restore`.
  - **Reformatting recognized** in the hand-edit error, through an optional
    `EditBackend.equivalent(a, b)`.
  - **Adopting reports a count.**
  - Also narrows ADR-0015: a different definition of an existing name is a conflict only
    when this run didn't record inserting it.
- **`(2/3)` manifest and generated files.** Edit records (`[[edits]]`, anchor and op
  serialization) moved to `(3/3)`, next to the edits that use them, so nothing is
  serialized here that no run writes yet. Even so, `(2/3)` came to about 1,670 lines
  (about half tests), over the ~1,500 target; the maintainer accepted that rather than
  moving the reformatting check, since `(3/3)` is the tighter one. Also in `(2/3)`, as
  asked in #12: F5 warns when it updates a file other runs of the generator also write
  (added to ADR-0017). Re-running `license` with another `--kind` is now an update with
  that warning instead of a conflict. Implementation choices:
  - The engine's file rows live in `_regenerate.py`; `execute()` turns them on with
    `generator=`, and `run()` always does.
  - A dry run never mentions the manifest in its summary, as in the mockups (ADR-0017
    says "was (or would be) updated"; `Result.manifest_updated` still says it would be).
  - Two ops in one plan creating the same file with different content stay a conflict;
    identical ones are compared with the first op's content, not the file.
  - Review fixes: F5 sets `runs` to just this run and names the runs it replaced
    ("last written by …"), instead of listing every run that ever wrote the file and
    advising a re-run that would roll it back (ADR-0017 updated). Edits to a file skipped
    as deleted are skipped with it, instead of failing. The hand-edit hint doesn't offer
    `--keep` alone when there are conflicts, and NaN options are rejected (they never
    match, so they'd pile up in `runs`).
  - **For `(3/3)`:** with `--keep`, edits to the kept file are still applied to the
    hand-edited text, while the warning says the new version wasn't written. E1–E6 must
    say whether that's right, and the message must not imply the file was left alone.
- **`(3/4)` edit records and E1–E6.** The planned `(3/3)` (edits, `status`, showcase)
  would have been ~1,650 lines; the maintainer chose to move `status` and the showcase to
  `(4/4)`. Choices made here:
  - **Edits are classified with `apply` alone**, by applying the recorded op: unchanged
    means there, a `ConflictError` means a definition changed by hand, anything else (or
    a missing anchor) means removed. So the rows work for ops from packages without new
    backend methods; two optional ones help matching: `identity(op)` (definitions by
    name) and `equivalent` (reused from `(2/3)`, so code laid out differently is the
    same edit). Definitions are updated with a new `InsertInto(..., replace=True)`.
  - **`--keep` and edits** (the question above): edits still apply to a kept file, and
    the warning now says "kept your changes to X instead of writing joinwright's new
    version." (ADR-0017). Edits to a file the run writes itself are applied as new.
  - Package ops' records have no `code`, so `fields` (a canonical table) identifies them;
    turning a record back into an op only uses already-imported modules.
  - Review fixes (#14): a stale edit still in the file says so ("but it's still in the
    file; remove it if the new code replaces it"), since a changed statement is inserted
    next to the old one; and warnings name definitions by `identity`, like the hand-edit
    list. Updating changed statements in place is on the roadmap.
- **`(4/4)` `joinwright status` and the showcase.** `status` was written in `(3/4)` and
  moved here when that PR was split. Since then: `WHAT` names a definition by its
  `identity`, like the warnings, and a record whose op fails to apply (e.g. invalid
  recorded code) is `can't be checked` rather than `unknown kind` (ADR-0018 notes both).
  `_table` is shared by `list` and `status`; `WHAT` is the column cut to the terminal.
  Showcase §9 shows the manifest, `status`, a hand-edited file (blocked run,
  `--dry-run --overwrite`, `--keep`, `--overwrite`) and a removed edit (one warning, a
  quiet re-run, `--restore`), and replaces `docs/proposals/phase-4-mockups.md`. The
  mockups' other sessions (a definition changed by hand, stale entries, a broken
  manifest, the Python API) are covered by tests. Its sessions use `printf`, `grep` and
  `mv` rather than `sed -i`, which differs between macOS and Linux. Review fixes (#15):
  a file that can't be read (not UTF-8, a directory, a link outside the project) is a
  `can't be read` state instead
  of stopping `status`; `WHAT` isn't cut below 24 characters; an empty manifest says
  "Nothing is recorded".

### Phase 11

- **A blank line that may be the user's stays.** `prune` takes the blank lines that came with a statement, but
  where it can't tell whose one is, it leaves it. A file without a newline at its end, which got an edit
  there, keeps the newline it was given.
- **Names in strings count as uses of an import only where Python code usually has them:** `__all__`,
  annotations, subscripts such as `Optional["User"]`, `type` statements, calls such as `cast` and `TypeVar`,
  and type comments. Any other string is only text, so an
  import that's only used by name in one, as in `eval("os.getcwd()")`, goes.
- **A definition that the file still uses stays,** like an import. ADR-0032 only named imports, so the review
  of #36 added a row. `prune` now cuts everything first and then puts back what's still used, which also
  handles definitions that use each other, and is much faster with many edits in one file.
- **Code that ends in `"""` was recorded wrong** by 0.1.0 and 0.2.0. Such entries are read as what they
  meant, so nothing has to be done about them.
- **Markers the user placed are inherited.** If a second run fills the same region, its entry gets the first
  one's `adopted = ["markers"]`, so the markers stay whichever run goes last.
- **Names that `for` and `with … as` bind count as definitions** for `prune`, and `prune .` means the whole
  project. Both are from the review of #36.
- **An import that the file has in one branch of an `if` or `try`,** with an alternative in another, counts as
  there, so nothing is added. ADR-0034 only says that it's no conflict, but adding `import tomllib` at the top
  would break the file where the `except` was needed. It goes for `if … else` too, but not for
  `if TYPE_CHECKING:`, whose imports aren't there when the code runs.
- **In `regenerate`, an import that another generator has too is replaced if that one's turn is still to come,**
  as for a shared value. If both generators now import the name from elsewhere, neither could go first
  otherwise. If the other one still wants the old import, it's a conflict, and nothing is written.
- **An import that someone pointed elsewhere by hand** stops the run in Python too, as it did in TypeScript.
  0.2.0 skipped it as removed by hand. If a run of 0.2.0 has recorded that, it's still skipped.
- **The authoring guide has two corrected rows** in `(3/4)`, since they'd be wrong otherwise. The table of what
  replaces what came with `(4/4)`.
- **The showcase has a first `prune` session** already, next to the run that turns an option off. The rest of
  it, and the authoring guide, came with `(4/4)`.
- **`(4/4)` checks:** `regenerate --check` stops at a hand edit with exit code 3, as `regenerate` does. A file that
  someone deleted only gets the usual warning there, since no file would change; `status --check` fails for it.
- **The hook's test needs PyPI**, since pre-commit installs the hook's environment. Without a connection it's
  skipped, but never in CI. pre-commit is a development dependency for it.
- **Files that change during a run are compared by their bytes**, so a changed line ending counts too.
- **The trial on `project-kit`:** the maintainer tried `regenerate --check` on a project made with it, in a clean
  clone. It wasn't tried in GitHub Actions, since `project-kit` is private.
- **`(fix, TypeScript)` adds to the rule of `(fix)`**, in a section of its own in ADR-0034: what fields of a class need,
  `let x;` without a value, other code on the same line, missing semicolons, and which calls and blocks TypeScript
  has. `_order.py` got blank lines and shared lines that depend on the language, and is otherwise the same for both.
- **The tests of `(fix, TypeScript)` run the files with Node**, which can leave out types since 22.18. Without it they're
  skipped where they need it, but never in CI, which installs Node 24. Node can't run decorators, namespaces and
  enums that way, so decorators and namespaces are only checked by their text, and an enum runs as an object.
- **Known limit:** a TypeScript `function` that becomes a `const` is updated where it is, though what's above it
  may use it. ADR-0034 lists it with what the rule doesn't see.
- **`(comments)` is for Python only**, since both languages together were too large for one PR. The rules are in
  `_comments.py`, which knows nothing about Python, so TypeScript needs only what finds and writes its comments.
- **A manifest entry keeps a generated comment that someone deleted or changed**, though it isn't in the file. Without it, the
  next run would take the generator's for new and write it. ADR-0037 says where else that's needed.
- **`str.splitlines()` isn't for lines of code**: it also splits at a form feed or U+2028 in a string, and the tokenizer
  doesn't. That lost a comment in `(comments)`. `lines_of` counts them for a Python statement, and `split_lines` for a file.
- **ruff also formats Python code in Markdown.** It moved the comments in ADR-0037's example of what libcst drops to the
  margin, so that one is marked as `text`.
- **`(comments, TypeScript)` adds two things to ADR-0037**: no comment is written where other code on the line would be
  commented out, and one below the generator's last statement is left alone.
- **`(comments, TypeScript)` review (#43):** a block comment of several lines could turn the check off for the whole
  definition. An error while comparing was caught, and counted as "no comments". The engine doesn't catch it any more, and
  a test puts four kinds of comment between any two tokens of 20 samples.
- **`(fix, packages)`: a test in one process hid that `prune` didn't work.** A record is only turned back into a package's operation
  if its module is imported, and in the tests it always was. So one test runs `prune`, `forget --prune` and `run` in a process
  of their own.
- **A backend whose `apply()` adds a line** can't show a hand edit, and earlier runs may have left a line for each generator.
  ADR-0038 says what happens then, and the tests run each story with both kinds of backend.

### Phase 2

- **Run hands-on** (see *How this phase is run* above). In `(1/4)` the maintainer accepted
  every recommendation in the decisions brief (D1–D11) and answered the mockup questions
  Q1–Q7: ADR-0002 (Click) accepted, ADRs 0006–0011 added.
- **Mockups kept longer than planned:** the plan said the proposal files would be deleted
  before `(1/4)` merges. The decisions brief is, but the agreed CLI mockups stay as the spec
  for `(3/4)` and `(4/4)`, until the showcase replaces them.
- **Example generator:** `license` (MIT and Apache-2.0), written by the maintainer on the
  `(2/4)` branch.
- **New from review (Q5, Q7):** errors carry an optional CLI `hint`, and clash warnings
  are scoped to the name a command is about, with `run` saying which generator it used.

- **`(2/4)` generator API:** `generators.py` (decorator, `Generator`, `Context`),
  `discovery.py` and `runner.py` (`joinwright.run()`). The definition-time half of
  `options.py` (checking options classes, ADR-0007) landed here too, because `@generator`
  has to reject bad options when it runs; turning options into Click flags is `(3/4)`.
  Implementation details are recorded at the end of ADR-0006 and ADR-0008.
- **Bug found by a test:** re-discovering re-executed project-local files and created new
  options classes, so an options object from one discovery was rejected by the next.
  Unchanged files are now reused.
- **For the authoring guide (Phase 7):** a generator that reads the project can stop being
  idempotent if it reads its own output (e.g. it lists `*.txt` and creates a `.txt`). The
  second run then conflicts. Worth a section in `docs/authoring.md`.
- **Possible API nit:** `ops.Operation` doesn't exist (`Operation` is exported from
  `joinwright`), and it's a natural thing to write in a return annotation. Not changed.

- **`license` written by the maintainer** (commit ef2a3d1). The Apache-2.0 template is
  byte-identical to apache.org's text, pinned by a SHA-256 check in the tests.
- **Options that depend on another option.** Writing `license` showed that `--holder` and
  `--year` only apply to `--kind mit`: an Apache-2.0 LICENSE is the verbatim text, and its
  copyright notice goes in per-file headers. The maintainer chose to make both options
  optional and check the combination in `__post_init__` (a `ValueError` is a usage error,
  exit `2`, per ADR-0007). The options model can't express "required when X", so `--help`
  only says it in the help text. Not designing anything for this unless more generators
  need it. Design §5 and the mockups (§2, §7) are updated; a `license-header` generator
  for per-file notices is on the roadmap.

- **`(3/4)` CLI, options and formatting:** `cli.py` (Click), the Click half of options
  (ADR-0007) and `formatting.py` (ADR-0011). The agreed mockup sessions are CLI tests.
  Details are in the implementation notes of ADR-0007, ADR-0010 and ADR-0011.
- **Formatting moved earlier than pipeline step 7:** each file is formatted as it's
  produced, before the conflict check, because formatting afterwards makes every re-run a
  conflict. Phase 3 has to revisit this for edits to existing files (design §7).
- **Small additions to the agreed CLI:** `list`/`show` take `--project`/`--no-local`; a
  real run's `created` lines go to stdout; `joinwright run --help` lists the generators.
  The mockups were updated where wording differed (conflict from `Render`, the options
  error names the generator, the template error is one line).
- **Design §12** now lists the generator errors and `OptionsError` from `(2/4)`, and the
  new `FormatError`.
- **From review (#7):** `--no-local` (and `joinwright.run(..., local=False)`) must also
  skip the project's formatter commands, which ran even on a dry run: `--no-local` means
  "run none of this repository's code". ADR-0009 and ADR-0011 are updated. Formatter
  commands also got a 60-second timeout per file. The six decisions in the PR were
  accepted as implemented.

- **`(4/4)` showcase:** `docs/showcase.md` has eight sections, run against four fixture
  projects in `examples/showcase/` (`starter`, `local-generators`, `mistakes`,
  `formatting`). It covers every session from the mockups and adds formatting, `--no-local`
  and the Python API. The mockups are deleted.
- **How the showcase is generated:** a `<!-- session: PROJECT -->` marker before a
  `console` block names the fixture project. The `$ ` lines are written by hand;
  `scripts/update_showcase.py` runs them in a real shell, in a fresh temporary copy of the
  project, and writes stdout and stderr interleaved, as a terminal shows them, with
  `[exit N]` for failures. `NO_COLOR` and an 88-column width keep it reproducible, and a
  session whose output contains the temporary path is an error. CI runs `--check` in the
  lint job. The script has its own tests and is type-checked; `examples/` and `scripts/`
  are in the sdist, since the tests use them.
- **Shown, not built here:** generators from installed packages aren't in the showcase,
  since that needs a package installed into the environment. The showcase says they
  exist; the CLI tests cover them.
- **`--no-local` scope** (from the discussion after #7): ADR-0009, design §10, the
  `--no-local` help text and the showcase now say it doesn't skip generators from
  installed packages.
