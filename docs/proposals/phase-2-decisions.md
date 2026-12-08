# Phase 2 decisions brief

**Status:** waiting for the maintainer's decisions. Once they're made, each one becomes an
ADR (or a design update) in this PR, and this file is deleted before merging.

Phase 2 adds the parts people touch directly: the `@generator` API, discovery, and the
`joinwright list / show / run` commands. The decisions below are open. Each has options and
a recommendation, then a **Decision** line for you to fill in. Answer in a review comment
on the line, or in chat as e.g. "D1 A, D2 A but …". What the CLI looks like as a result is
in [`phase-2-cli-mockups.md`](phase-2-cli-mockups.md).

| # | Decision | Recommendation |
|---|---|---|
| [D1](#d1-cli-library) | CLI library | Click |
| [D2](#d2-what-a-generator-receives-and-returns) | What a generator receives and returns | `(opts, ctx)`, read-only `Context`, returns a `Plan` or a list of ops |
| [D3](#d3-how-generators-are-defined-and-registered) | How generators are defined and registered | Decorator returns a `Generator` object; no global registry |
| [D4](#d4-options-to-cli-flags) | Options → CLI flags | All `--flags`, kebab-case, help from field metadata |
| [D5](#d5-discovery-name-clashes-and-broken-plugins) | Name clashes and broken plugins | Later source wins, with a warning; broken plugins are skipped with a warning |
| [D6](#d6-project-local-generators-load-without-an-opt-in) | Project-local generators: opt-in? | No opt-in; show where each generator comes from |
| [D7](#d7-finding-the-project-root) | Finding the project root | Current directory, unless `--project` |
| [D8](#d8-does-run-write-by-default) | Does `run` write by default? | Yes; `--dry-run` previews |
| [D9](#d9-formatting) | Formatting | Off unless configured |
| [D10](#d10-the-python-equivalent-of-run) | `joinwright.run()` | `run(name, *, project, options, dry_run)` |
| [D11](#d11-the-built-in-example-generator-you-write-it) | The built-in example generator | `license`, written by you |

---

## D1. CLI library

[ADR-0002](../decisions/0002-cli-library.md) (Proposed) recommends Click. Since Phase 0 one
more point favors it: Click exits with code `2` on usage errors, which is the code
[design §11](../design.md#11-cli-provisional-settle-in-phase-2) now reserves for them.

- **A. Click.** Small and stable, has `CliRunner` for tests, and building commands from
  option dataclasses at runtime is straightforward.
- **B. Typer.** Builds commands from function signatures, which fights per-generator
  options known only at runtime. Pulls in Rich and Shellingham.
- **C. Cyclopts.** Modern and type-hint driven, but younger, with less precedent for
  dynamic commands.
- **D. argparse.** No dependency, but more work for subcommands, colors and tests.

**Recommendation:** A.

> **Decision:**

---

## D2. What a generator receives and returns

The design says `fn(opts, ctx) -> Plan`, but never defines `ctx`. The design also says
generators are pure: "no I/O besides reading through the provided context". Many
generators need to look at the project, e.g. "does `app/main.py` exist?" or "which modules
are under `app/routes/`?".

**Recommended shape:**

```python
from dataclasses import dataclass, field
from enum import Enum

from joinwright import Context, Plan, generator, ops


class Kind(Enum):
    MIT = "mit"
    APACHE = "apache-2.0"


@dataclass
class LicenseOptions:
    holder: str = field(metadata={"help": "Copyright holder, e.g. 'Ada Lovelace'."})
    year: int = field(metadata={"help": "Copyright year."})
    kind: Kind = Kind.MIT


@generator("license", options=LicenseOptions, description="Add a LICENSE file.")
def license_file(opts: LicenseOptions, ctx: Context) -> Plan:
    return Plan(
        [ops.Render(f"{opts.kind.value}.txt.j2", "LICENSE", holder=opts.holder, year=opts.year)]
    )
```

with a small, **read-only** `Context`:

```python
class Context:
    project: Path  # the resolved project root
    generator: str  # the name being run

    def read(self, path: str) -> str | None: ...  # same view as the engine: \n endings
    def exists(self, path: str) -> bool: ...
    def glob(self, pattern: str) -> list[str]: ...  # project-relative paths, sorted
```

Reads go through the same `Workspace` the engine uses, so path rules and symlink handling
are identical. Later, the recorded reads can tell watch mode or partial runs (roadmap)
which inputs a generator depends on.

Sub-questions:

- **a. Context.** **A.** read-only `Context` as above (recommended). **B.** no context; the
  function gets only `opts` and reads files with `pathlib` if it wants. Simpler, but reads
  bypass the path rules and can't be tracked or faked in tests.
- **b. Generators without options.** **A.** `options=` may be left out, and `opts` is then
  an empty options object, so the signature is always `(opts, ctx)` (recommended).
  **B.** the signature depends on whether there are options.
- **c. Return value.** **A.** a `Plan`, or a list of ops that gets wrapped in one
  (recommended: less ceremony for the common case). **B.** always a `Plan`.
- **d. Templates.** Per [ADR-0003](../decisions/0003-templates-belong-to-the-plan.md), the
  decorator fills in `Plan.templates` when the plan doesn't set it. Default location:
  **A.** a `templates/` directory next to the generator's module, shared by the generators
  in that module's directory (recommended; one simple rule for packages and project-local
  generators). **B.** `templates/<generator-name>/`. Either way,
  `@generator(..., templates=...)` overrides it.

  "The generator's module" is the Python file the `@generator` function is defined in;
  joinwright finds it from the function's `__module__`. Under A, for a package:

  ```
  joinwright_fastapi/
    router.py              ← @generator("fastapi-router") is defined here
    templates/
      router.py.j2         ← ops.Render("router.py.j2", ...)
  ```

  and for project-local generators, where every file in the directory shares one
  `templates/` folder:

  ```
  .joinwright/generators/
    docs.py                ← @generator("changelog") and @generator("readme")
    release.py             ← @generator("release-notes")
    templates/
      changelog.md.j2
      readme.md.j2
      release/notes.md.j2  ← subfolders keep groups apart: ops.Render("release/notes.md.j2", ...)
  ```

  Built-ins follow the same rule inside joinwright (`joinwright/builtins/license.py` with
  `joinwright/builtins/templates/`). Under B, each generator would get its own folder
  instead (`templates/changelog/`, `templates/release-notes/`). Templates are then
  separated automatically, but generators can't share one without reaching into another
  generator's folder.

> **Decision:**

---

## D3. How generators are defined and registered

- **A. `@generator` returns a `Generator` object** (name, description, options class,
  templates, and the function; calling it calls the function, so it stays easy to test).
  There's no global registry. Discovery collects `Generator` objects:
  - built-ins from a list in joinwright,
  - entry points: each entry in the `joinwright.generators` group points at one
    `Generator` object, e.g. `license = "my_pkg.generators:license_file"`. The entry point
    name must match the generator name (a mismatch is a warning).
  - project-local: every top-level `Generator` in `.joinwright/generators/*.py`.
- **B. The decorator registers into a global registry as a side effect of import.**
  Entry points then point at modules. Less to write per entry point, but importing a
  module changes global state, which makes tests order-dependent and hides where a
  generator came from.

Generator names: lowercase kebab-case (`[a-z][a-z0-9-]*`), checked when the decorator
runs. Plugins choose a distinctive name themselves (e.g. `fastapi-router`); there's no
`package:name` namespacing.

**Recommendation:** A, with kebab-case names.

> **Decision:**

---

## D4. Options to CLI flags

How an options dataclass becomes command-line flags. Field types from
[design §10](../design.md#10-generators-and-discovery): `str`, `int`, `bool`, `Path`, `Enum`,
`list[str]`.

| Topic | Recommendation | Alternative |
|---|---|---|
| Required fields | `--flag` marked required | Required fields become positional arguments (`joinwright run fastapi-router invoices`) |
| Naming | `snake_case` → `--kebab-case` | Keep underscores |
| `bool` | `--x/--no-x`, default from the dataclass | Flag only, so it can only be turned on |
| `Enum` | Choices are the enum **values** (`--kind apache-2.0`) | Enum names (`--kind APACHE`) |
| `list[str]` | Repeat the flag (`--tag a --tag b`) | Comma-separated (`--tags a,b`) |
| Optional | Also support `T \| None = None` | Only the listed types |
| `float` | Also support it (cheap to add) | Leave out until needed |
| Help text | `field(metadata={"help": "…"})` | Parse attribute docstrings |
| Invalid values | Errors from the dataclass's `__post_init__` (`ValueError`) become usage errors, exit `2` | Exit `1` |
| Unsupported type | Error when the decorator runs, naming the field and its type | Error only when run |
| Reserved names | Fields can't be named like `run`'s own flags (`dry_run`, `project`, `debug`, …); checked when the decorator runs | Prefix generator flags |

**Recommendation:** the middle column.

> **Decision:**

---

## D5. Discovery: name clashes and broken plugins

Sources, in order (design §10): built-ins, then installed packages (entry points), then
project-local files.

- **a. Name clashes.** **A.** the later source wins, a warning names both, and
  `joinwright list` shows each generator's source (recommended; the design already says
  this). Two generators with the same name **within one source** are an error. **B.** any
  clash is an error.
- **b. A plugin that fails to import.** **A.** `list` skips it with a warning naming the
  package and the error, and `run`/`show` for that name fail with the import error
  (recommended: one broken package shouldn't break every command). **B.** any import
  failure is an error for every command.

> **Decision:**

---

## D6. Project-local generators load without an opt-in

Loading `.joinwright/generators/*.py` runs code from the repository. Design §15 asks
whether that needs an opt-in.

- **A. No opt-in.** Running `joinwright` in a repository executes its project-local
  generators, just as running `pytest` executes its `conftest.py` and `make` runs its
  Makefile. `joinwright list` shows the file each generator came from. A `--no-local` flag
  skips them. This is documented. (Recommended.)
- **B. Opt-in in the repository** (`[tool.joinwright] local-generators = true`). This
  protects against nothing, because a hostile repository opts itself in. It only adds a
  step.
- **C. Per-user trust, like `direnv allow`.** `joinwright trust` records the project (and a
  hash of its generator files) in the user's config directory, and untrusted projects
  don't load local generators. This does protect people who run `joinwright` in a
  repository they just cloned, but costs a command, a config file outside the repo, and
  friction every time a generator file changes.

**Recommendation:** A. joinwright isn't meant to run untrusted code safely (design §1
non-goals), and B only looks like protection. If you want real protection, choose C.
This is the decision with the most security weight in Phase 2.

> **Decision:**

---

## D7. Finding the project root

The project root is what every plan path is relative to.

- **A. The current directory**, or `--project PATH` (recommended). Predictable: what you
  see is where files go.
- **B. Walk up from the current directory**, like git: use the nearest directory containing
  `.joinwright/`, else the nearest with `pyproject.toml` or `.git`, else the current
  directory. More convenient when you're in a subdirectory, but surprising in monorepos
  with several `pyproject.toml` files. The CLI would print the root it chose.

Either way, project-local generators are looked up in `<root>/.joinwright/generators/`.

> **Decision:**

---

## D8. Does `run` write by default?

- **A. `run` writes; `--dry-run` shows the diff and writes nothing** (recommended; this is
  design §11, and how Rails and Angular generators behave). A real run prints a short
  summary of created and modified files. The project is normally under git, and
  joinwright refuses to overwrite content it doesn't own.
- **B. `run` shows the diff and asks "Apply these changes? [y/N]"** on a terminal; `--yes`
  skips the prompt; without a terminal it needs `--yes` or `--dry-run`. Safer for people
  trying joinwright for the first time, but scripts and CI always need `--yes`.
- **C. `run` is a dry run by default; `--write` applies.**

Related: should a real run also print the full diff? Recommendation: no, only the summary
(`--diff` could be added later). See the mockups.

> **Decision:**

---

## D9. Formatting

Design §15 asks whether formatting runs by default when a formatter is detected.

- **A. Off unless configured** (recommended):

  ```toml
  [tool.joinwright.format]
  "*.py" = ["ruff", "format", "-"]
  ```

  Each command reads a changed file on stdin and writes it to stdout. Formatting happens
  before the diff, so dry runs show formatted output and re-runs stay idempotent.
  `--no-format` turns it off for one run. In Phase 2 this is just the hook; the example
  generator doesn't need it.
- **B. Auto-detect** (e.g. run ruff when `[tool.ruff]` is in `pyproject.toml`). Convenient,
  but once joinwright edits existing files (Phase 3) it would also reformat code the
  generator didn't touch, giving noisy diffs. Output would also depend on which ruff
  version is installed.
- **C. Leave formatting to generators.** Each generator formats its own output. Simple for
  joinwright, but every generator author has to solve the same problem.

> **Decision:**

---

## D10. The Python equivalent of `run`

```python
result = joinwright.run(
    "license",
    project=".",
    options={"holder": "Ada Lovelace", "year": 2026},  # or a LicenseOptions instance
    dry_run=True,
)
print(result.diff)
```

- `options`: a mapping of field names to already-typed values (no string parsing; that's
  the CLI's job), or an instance of the options class. Missing required fields and unknown
  names raise errors.
- `dry_run` has no default, like `execute()`.
- Discovery is the same as the CLI's (D5–D7), so it finds the same generators.

**Recommendation:** as above.

> **Decision:**

---

## D11. The built-in example generator (you write it)

You've said you'd like to write this one yourself, as the first generator author. Once the
API from D2–D4 is up on the next checkpoint branch (Phase 2 (2/4)), you write the generator
and its templates there, and I wire it in, test it and fix whatever rough edges you hit.
It should only use `CreateFile`/`Render`, and ideally exercise several option types.
Candidates:

| Generator | Options it exercises | Notes |
|---|---|---|
| `license` | `Enum` (kind), `str` (holder), `int` (year) | Year must be an option, not "this year": a default that changes over time makes the re-run next January a conflict. A nice idempotency lesson for the showcase. |
| `gitignore` | `list[str]` (languages), `bool` | Needs a small set of templates; output depends on how they're combined. |
| `editorconfig` | `int` (indent), `bool`, `Enum` (line endings) | Very small; maybe too small to show much. |

**Recommendation:** `license` with MIT and Apache-2.0 templates, since it covers the most
option types in the least code.

> **Decision:**
