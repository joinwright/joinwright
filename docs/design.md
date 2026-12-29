# joinwright design

> **Living document.** Update it in the same PR as any change that alters what is
> described here. Significant decisions also get a record in [`decisions/`](decisions/). "Phase N"
> says when something was built; see the [plan](plan.md).

## 1. Purpose

joinwright is a Python library and CLI for **writing code generators**. A generator says
*what* should change in a project; joinwright handles *how*:

- rendering new files from templates,
- editing existing files safely, by syntax rather than by regex,
- previewing every change as a diff before anything is written,
- re-running without duplicating code (idempotency),
- detecting and protecting hand edits to generated code on regeneration.

### Goals

- **Declarative generators.** A generator is a small function that returns a plan. It never
  touches the disk.
- **Safe edits to existing code.** Inserting an import, a route registration or a list entry
  into a file the user owns, preserving their formatting and comments.
- **Dry run by default in spirit.** Every run can show a unified diff of the whole change.
- **Regeneration safety.** A manifest records what joinwright wrote, so a later run can tell
  "unchanged generated code" from "generated code someone edited".
- **Language-neutral core.** Operations express intent; per-language backends implement it.
  Python, TypeScript, TOML, JSON and YAML have one; others can follow.
- **Easy to extend.** Third parties can publish generators and backends as packages.

### Non-goals (for now)

- Whole-project scaffolding with interactive prompts (Cookiecutter/Copier already do this
  well; joinwright may interoperate later, see the [roadmap](roadmap.md)).
- Refactoring tooling (rename symbol across a codebase, etc.).
- A GUI. A CLI and a Python API are the interfaces.
- Executing untrusted generators safely. Generators are Python code and run with the user's
  permissions, like any other installed package.

## 2. Concepts

| Term | Meaning |
|---|---|
| **Project** | The target directory being generated into. Usually a repo root. |
| **Source** | Something that reads input (a Python module, a DB schema, a YAML spec, CLI options) and produces a **model**. Reusable across generators. A way to organize a generator's code: joinwright has no API for it. |
| **Model** | Plain typed data (dataclasses) describing the input, e.g. a list of tables or functions. Also only a convention. |
| **Generator** | A function `(options, context) -> Plan`, turned into a named `Generator` object by `@generator`. Pure: no I/O besides reading through the read-only `Context` ([ADR-0006](decisions/0006-generator-api.md)). |
| **Plan** | An ordered list of **operations**, plus the **templates** its `Render` ops use ([ADR-0003](decisions/0003-templates-belong-to-the-plan.md)). |
| **Operation (op)** | A declarative change: create/render a file, add an import, append to a list, insert into a class, set a config key. Every op must be idempotent. |
| **Anchor** | Where an edit applies inside a file: a module, class, function, named variable or statement (shared across languages, interpreted by each backend, [ADR-0015](decisions/0015-anchors-and-code-ops.md)), a config key path, or a marked region. |
| **Edit backend** | Implements ops for one file type (Python via libcst, TOML via tomlkit, TypeScript via tree-sitter, ...). Chosen by file extension. |
| **Engine** | Executes a plan: applies ops in memory, validates, formats, produces a diff, writes files, updates the manifest. |
| **Manifest** | `.joinwright/manifest.toml` in the project: what was generated, by which generator, with content hashes. |
| **Region** | A span of a file joinwright owns: a whole generated file, or a snippet it inserted. |

## 3. Architecture

```
            ┌──────────── generator authors write ────────────┐
 Sources ──▶│ Generators (@generator functions)  ──▶  Plan    │
 (models)   └─────────────────────────────────────────┬───────┘
                                                      │ ops
                                                      ▼
 ┌──────────────────────────── Engine ──────────────────────────────┐
 │ Workspace (in-memory view of project files)                       │
 │   └─ for each op: pick EditBackend by path → apply → new text     │
 │ Validate (re-parse) → Format (optional: ruff, prettier, ...)      │
 │ Diff (unified, whole plan) → [dry run stops here]                 │
 │ Manifest check (hand edits? conflicts?) → Write files → Update    │
 └───────────────────────────────────────────────────────────────────┘
                     ▲                          ▲
                CLI (`joinwright ...`)     Python API (`joinwright.run(...)`)
```

Key property: **everything before "Write files" happens in memory.** A dry run and a real
run share the same code path and differ only in the final step.

## 4. Package layout

```
src/joinwright/
  __init__.py          # public API re-exports
  _paths.py            # validation and normalization of plan paths          (Phase 1)
  _plan.py             # Plan, base Operation type                           (Phase 1)
  ops/                 # operation definitions (data only, no behavior)
    _files.py          #   CreateFile, Render (Phase 1), CreateOnce (ADR-0024); DeleteFile later
    _code.py           #   InsertInto, AppendToList: shared, at an anchor (ADR-0015, Phase 3)
    _imports.py        #   AddImport: shared (Phase 3; ADR-0026, Phase 8)
    _config.py         #   SetKey, AppendToArray (ADR-0019, Phase 5), AddDependency (ADR-0022)
    _region.py         #   ReplaceRegion, marker comments (ADR-0021, Phase 5)
  anchors.py           # Module, Class, Function, Variable, Statement (ADR-0015, Phase 3)
  _workspace.py        # in-memory view of project files, FileChange       (Phase 1)
  _engine.py           # execute(plan) → Result (diff, writes, manifest)   (Phase 1)
  _repeat.py           # joinwright regenerate and forget (ADR-0031)       (Phase 10)
  _prune.py            # joinwright prune and forget --prune (ADR-0032)    (Phase 11)
  _overlap.py          # which records cover a name, a key or a file (ADR-0032, ADR-0033)  (Phase 11)
  _batch.py            # what the runs of one regenerate share (ADR-0031)  (Phase 10)
  _regenerate.py       # re-runs against the manifest: F1–F8 (ADR-0017)     (Phase 4)
  _edits.py            # is a recorded edit still there, as recorded?      (Phase 11)
  _diff.py             # unified diff rendering                            (Phase 1)
  _render.py           # Templates: Jinja2 environment and loaders         (Phase 1)
  backends/
    _base.py           # EditBackend protocol + registry (ADR-0014)          (Phase 3)
    _python_cst.py     # libcst backend                                      (Phase 3)
    _python_remove.py  # removing Python edits (ADR-0032)                    (Phase 11)
    _python_uses.py    # does a file still use what's gone from it? (ADR-0032)  (Phase 11)
    _cutting.py        # cutting code out of a text, with its lines (ADR-0032)  (Phase 11)
    _comments.py       # whose comments they are, and what an update does (ADR-0037)  (Phase 11)
    _config.py         # what config backends share: key paths, rules, check (Phase 5)
    _config_toml.py    # tomlkit backend (ADR-0019)                          (Phase 5)
    _config_json.py    # JSON: stdlib json + splicing (ADR-0020)             (Phase 5)
    _config_yaml.py    # ruamel.yaml, extra yaml (ADR-0020)                  (Phase 5)
    _region.py         # marked regions in any file (ADR-0021)               (Phase 5)
    _tree_sitter.py    # what tree-sitter backends share: splices, lists (ADR-0026)  (Phase 8)
    _typescript.py     # TypeScript, extra typescript (ADR-0026, ADR-0027)   (Phase 8)
    _typescript_remove.py  # removing TypeScript edits (ADR-0032)            (Phase 11)
    _typescript_uses.py    # does a file still use what's gone from it?      (Phase 11)
    _anchors.py        # errors for anchors, for every language              (Phase 8)
  _manifest.py         # manifest model, run keys, hashing, TOML (ADR-0016)  (Phase 4)
  _records.py          # edits ↔ manifest records (ADR-0016)                 (Phase 4)
  _status.py           # joinwright status (ADR-0018)                        (Phase 4)
  _generators.py       # @generator, Generator, Context, NoOptions           (Phase 2)
  _discovery.py        # built-ins, entry points, project-local; clashes     (Phase 2)
  _runner.py           # joinwright.run(): discover, build options, execute  (Phase 2)
  _builtins/           # built-in example generators and their templates/    (Phase 2)
  _options.py          # options dataclass → CLI flags (ADR-0007)            (Phase 2)
  _formatting.py       # configured formatter commands (ADR-0011)            (Phase 2)
  errors.py            # exception hierarchy                               (Phase 1)
  _cli.py              # Click CLI: list, show, run (ADR-0010)               (Phase 2)
  _new_generator/      # joinwright new-generator and its templates (ADR-0025)  (Phase 7)
  testing.py           # Project, assert_snapshot for generator tests (ADR-0023, Phase 7)
```

## 5. Public API

### Core (Phase 1)

A plan can be built and executed from Python without any generator:

```python
from joinwright import Plan, Templates, execute, ops

plan = Plan(
    [
        ops.Render("router.py.j2", "app/routes/invoices.py", name="invoices"),
        ops.CreateFile("app/routes/__init__.py", ""),
    ],
    templates=Templates.from_directory("templates"),
)
preview = execute(plan, ".", dry_run=True)  # nothing written
print(preview.diff)
execute(plan, ".", dry_run=False)  # writes the same changes
```

- `execute(plan, project, *, dry_run)` returns a `Result` with `changes` (a tuple of
  `FileChange(path, before, after)`, sorted by the file's real path, see §7.1), `diff` (one unified diff, `""` if
  nothing changed), `dry_run`, and the helpers `changed_paths` and `has_changes`.
  `dry_run` has no default, so every caller says whether files get written.
- `Templates.from_directory(path)` and `Templates.from_package(package, path="templates")`
  load templates; see [ADR-0003](decisions/0003-templates-belong-to-the-plan.md) and
  [ADR-0004](decisions/0004-jinja-environment-settings.md).
- With `generator="name"` (and `options=`), `execute` reads and writes the manifest
  (§9): `on_hand_edit="stop" | "keep" | "overwrite"` and `restore=` choose what happens to
  generated files changed or deleted by hand, and `Result` also has `kept`, `skipped`,
  `manifest_updated` and `recorded` (Phase 4,
  [ADR-0018](decisions/0018-status-and-python-api.md)). `joinwright.run()` always uses it.
- `joinwright.testing` (Phase 7, [ADR-0023](decisions/0023-testing-helpers.md)) has `Project` and
  `assert_snapshot` for generator tests; see §13. `import joinwright` doesn't import it.
- The public modules are `joinwright`, `joinwright.ops`, `joinwright.anchors`, `joinwright.errors`,
  `joinwright.testing` and `joinwright.backends`: the names in their `__all__`. Every other module
  starts with `_`. [ADR-0029](decisions/0029-the-public-api-and-what-stays-stable-in-0-x.md) says what stays stable between releases.
- Exported from `joinwright`, for plans: `Plan`, `Operation`, `ops`, `anchors`, `Templates`,
  `execute`, `Formatter`, `OnHandEdit`, `Result`, `Kept`, `Skipped`, `FileChange`,
  `JoinwrightError` and `__version__`; for generators: `generator`, `Generator`,
  `GeneratorFunction`, `Context`, `NoOptions` and `run`. Specific errors are in
  `joinwright.errors`.

### Generators (decided in Phase 2, [ADR-0006](decisions/0006-generator-api.md))

```python
from dataclasses import dataclass, field
from enum import Enum

from joinwright import Context, Plan, generator, ops


class Kind(Enum):
    MIT = "mit"
    APACHE = "apache-2.0"


@dataclass
class LicenseOptions:
    kind: Kind = field(default=Kind.MIT, metadata={"help": "License to add."})
    holder: str | None = field(default=None, metadata={"help": "Copyright holder; mit only."})
    year: int | None = field(default=None, metadata={"help": "Copyright year; mit only."})

    def __post_init__(self) -> None:
        # MIT puts the copyright line in LICENSE; Apache-2.0's LICENSE is the verbatim text,
        # and its notice goes in per-file headers. A ValueError here is a usage error (exit 2).
        has_notice = self.holder is not None and self.year is not None
        if self.kind is Kind.MIT and not has_notice:
            raise ValueError("--holder and --year are required for --kind mit")
        if self.kind is Kind.APACHE and (self.holder is not None or self.year is not None):
            raise ValueError("--holder and --year don't apply to --kind apache-2.0")


@generator("license", options=LicenseOptions, description="Add a LICENSE file.")
def license_file(opts: LicenseOptions, ctx: Context) -> Plan:
    context = {"holder": opts.holder, "year": opts.year} if opts.kind is Kind.MIT else {}
    return Plan([ops.Render(f"{opts.kind.value}.txt.j2", "LICENSE", **context)])
```

This is a shortened version of the built-in generator in
`src/joinwright/_builtins/license.py`, which also rejects a blank `holder`.

- `@generator` returns a `Generator` object; calling it calls the function. Names are
  lowercase kebab-case. Without `options=`, `opts` is an empty options object.
- `identity=("name",)` names the options that make a separate setup, and `identity=()` means one per
  project; a run replaces the earlier run of its setup (Phase 10,
  [ADR-0030](decisions/0030-changing-the-options-of-an-earlier-run.md)).
- The function returns a `Plan` or a list of ops. If the plan has no `templates`, the
  `templates/` directory next to the generator's module is used.
- `ctx` is a read-only `Context`: `project`, `generator`, `read(path)`, `exists(path)`,
  `glob(pattern)`, all through the engine's workspace.

```python
import joinwright

result = joinwright.run(
    "license", project=".", options={"holder": "Ada Lovelace", "year": 2026}, dry_run=True
)
print(result.diff)
```

CLI equivalent:

```bash
joinwright run license --holder "Ada Lovelace" --year 2026 --dry-run
```

The example in earlier versions of this section, a FastAPI router generator using Phase 3
ops, is [`examples/joinwright-fastapi`](../examples/joinwright-fastapi/) (Phase 6).

## 6. Operations

Rules every op follows:

1. **Data only.** Ops are frozen dataclasses. Behavior lives in backends and the engine.
2. **Idempotent.** Applying an op to its own output changes nothing. Tests enforce this for
   every op and backend.
3. **Fail loudly.** If an anchor can't be found, or is ambiguous, raise a clear error naming
   the file, the anchor and what was found instead. Never guess.
4. **Path-relative.** Paths are relative to the project root, use forward slashes, and may
   not escape it, including through symlinks (see §7.1).

The ops, with the phase each came in:

| Op | Phase | Notes |
|---|---|---|
| `CreateFile(path, content)` | 1 | Text only. No-op if the file exists with the same content (ignoring line-ending style); `ConflictError` if the content differs, until the manifest says joinwright owns it (Phase 4). |
| `Render(template, path, /, **context)` | 1 | Renders a template from the plan's `templates` ([ADR-0003](decisions/0003-templates-belong-to-the-plan.md)), then behaves like `CreateFile`. `template` and `path` are positional-only, so they can also be context variable names. |
| `CreateOnce(op)` | 7 | Wraps a `CreateFile` or `Render`. Creates the file if it isn't there, and otherwise leaves it alone. Never recorded in the manifest, for files people are meant to edit. A `PlanError` if another op in the plan creates the file ([ADR-0024](decisions/0024-create-once.md)). |
| `AddImport(path, module, names=())` | 3 | `import module` or `from module import names`, aliases written `"x as y"`. No-op if a module-level import already binds the same name to the same thing; missing names join an existing from-import ([ADR-0013](decisions/0013-add-import-rules.md)). An import that changes what a name means in the file is a `ConflictError` ([ADR-0034](decisions/0034-when-a-changed-statement-replaces-the-old-one.md)). On TypeScript files since Phase 8, e.g. `import { a } from "./m"` ([ADR-0026](decisions/0026-typescript-edits-with-tree-sitter.md)). |
| `AppendToList(path, anchor, value)` | 3 | `anchor` is a `Variable` assigned a list or tuple literal. No-op if an element means the same; keeps the list's layout ([ADR-0015](decisions/0015-anchors-and-code-ops.md)). On TypeScript arrays since Phase 8. |
| `InsertInto(path, anchor, code, position="end")` | 3 | `"start"`/`"end"` of a `Module`, `Class` or `Function` body, or `"before"`/`"after"` any anchor but `Module`. No-op if the statements are already in that body; a different definition of an existing name is a `ConflictError` ([ADR-0015](decisions/0015-anchors-and-code-ops.md)), or replaced where it is with `replace=True` (Phase 4). On TypeScript files since Phase 8 ([ADR-0027](decisions/0027-what-the-shared-ops-and-anchors-mean-in-typescript.md)). |
| `SetKey(path, key, value, *, replace=False)` | 5 | `key` is dotted (`"tool.ruff.line-length"`) or a sequence of keys; `value` is data (str, number, bool, list, dict). Missing tables on the way are created. No-op if the key has the same value; a different value, or a value on the way that isn't a table, is a `ConflictError`, unless `replace=True` for the value ([ADR-0019](decisions/0019-config-ops.md)). TOML, JSON and YAML. |
| `AppendToArray(path, key, value)` | 5 | No-op if an element is the same data (`1` isn't `true`); creates a missing array; keeps the array's layout ([ADR-0019](decisions/0019-config-ops.md)). |
| `AddDependency(path, requirement, *, key="project.dependencies")` | 6 | Adds a Python requirement to a TOML array. No-op if the array has any requirement for the same package, whatever its version or extras. Left out with a warning if a list under `project` has no `[project]` table or is `dynamic` ([ADR-0022](decisions/0022-add-dependency.md)). |
| `ReplaceRegion(path, region_id, content, *, position="end", comment=None, replace=False)` | 5 | Sets the lines between `BEGIN joinwright:<id>` and `END joinwright:<id>` markers in any text file. A missing region is added at the `"end"` or `"start"`; an empty one is filled; other content is a `ConflictError` unless `replace=True`. New markers use the file type's comment syntax, or `comment=` ([ADR-0021](decisions/0021-marked-regions.md)). |

## 7. Execution pipeline

1. **Resolve generator** by name (registry: built-ins, project-local, entry points).
2. **Build options** from CLI/API input, validated against the generator's options dataclass.
3. **Call the generator** → `Plan`.
4. **Load workspace**: lazily read the files the plan touches.
5. **Apply ops** in order against the workspace. Later ops see earlier ops' results.
6. **Validate** each changed file by re-parsing it with its backend.
7. **Format** changed files with configured formatters (optional; off by default in tests).
8. **Diff** the workspace against disk. A dry run returns here.
9. **Check the manifest** for hand edits and conflicts *(Phase 4)*.
10. **Write** changed files, then **update the manifest**. Writes are all-or-nothing as far as
    practical (write to temp files, then rename).

The result object carries the changes and the diff (Phase 1), and warnings, such as
"the generator that ran replaces another one" (Phase 2). A conflict or hand edit is an error, not
part of the result.

Steps 1–3 are implemented by `joinwright.run()` (Phase 2): discovery, building options
from a mapping, and calling the generator with a `Context` that reads through the same
workspace the plan is then applied in.

Step 7 is implemented in Phase 2 ([ADR-0011](decisions/0011-formatting.md)): a created
file's text is formatted as it is produced, **before** it's compared with the file on disk,
rather than after all ops have run. That keeps re-runs idempotent: a re-run compares
formatted output with the formatted file, instead of reporting a conflict. Files changed by
edits are formatted after all ops, and only if they were already formatted, so lines the
plan didn't touch never change; otherwise the result has a warning
([ADR-0012](decisions/0012-formatting-edited-files.md)).

The engine handles `CreateFile` and `Render` itself; other ops go to edit backends (§8,
Phase 3). Before any op runs, the engine finds the backend for each edit and checks that
every file the plan edits parses (step 6 for the input), so an unsupported op or a syntax
error fails before anything is applied. After each edit the file is parsed again. If any
op fails, nothing is written.

After the last op, every edit must still be in place, except in files the plan creates with
`CreateFile` or `Render`. A plan that changes its own edit is a `PlanError`: the next run would take
that for a change made by hand. So is an edit that was left out only because it came too early
([ADR-0028](decisions/0028-a-plan-cant-change-its-own-edits.md)).

### 7.1 Project files: paths, text and writes

Settled in [ADR-0005](decisions/0005-project-paths-text-and-writes.md):

- **Paths** in plans are project-relative with forward slashes, normalized (`./a//b` →
  `a/b`), and may use `..` only if the result stays inside the project. Symlinks are
  resolved when a file is read or written; a real path outside the project is an error.
  Writes to an in-project symlink go to its target. Files are tracked by real path, so a
  link and its target are one file: conflicting content through both is a
  `ConflictError`, and results and diffs name the real path.
- **Text** is UTF-8 (a BOM is kept; other encodings are an error). In memory, line endings
  are `\n`, and any run of `\r` before `\n` counts as part of the line ending. Changed
  files are written back with the style of their first line ending; new files use `\n`.
- **Writes** go to temporary files next to their targets first, then are renamed over
  them. If any temporary write fails, nothing in the project changes. Existing files keep
  their permissions; new files follow the umask.
- **Diffs** split lines on `\n` only (not on form feeds, a lone `\r` or Unicode line
  separators). Content lines end the way the file is written (`FileChange.newline`), so
  the diff of a `\r\n` file has `\r\n` lines, as `git diff` does, and applies with
  `git apply` (Phase 3). A file with mixed line endings is written with one style, so its
  diff may not apply to the original.

## 8. Edit backends

Settled in [ADR-0014](decisions/0014-edit-backends.md):

```python
class EditBackend(Protocol):
    @property
    def name(self) -> str: ...  # "python"

    @property
    def extensions(self) -> tuple[str, ...]: ...  # (".py", ".pyi")

    def supports(self, op: Operation) -> bool: ...
    def apply(self, source: str, op: Operation) -> str: ...
    def validate(self, source: str, path: str) -> None: ...  # raises ParseError

    # Optional (Phase 4, ADR-0017): same code and comments, so a difference is only
    # formatting. Used to recognize reformatting, and code laid out differently.
    def equivalent(self, a: str, b: str) -> bool: ...
    # Optional (Phase 4, ADR-0016): what identifies an op across changes to its code,
    # e.g. "function 'health'", so a generator can update a definition it inserted.
    def identity(self, op: Operation) -> str | None: ...
    # Optional (Phase 8, ADR-0026): the op in the file's language, for messages and `status`.
    def describe(self, op: Operation) -> str | None: ...
    # Optional (Phase 11, ADR-0032): the source without the edit. ConflictError if it has to stay.
    def remove(self, source: str, op: Operation) -> str: ...
    # Optional (Phase 11, ADR-0032): a name from the edit that source, which is without it, still uses.
    def still_uses(self, source: str, op: Operation) -> str | None: ...
    # Optional (Phase 11, ADR-0034, ADR-0038): whether new is a new version of old, and the source
    # with new in the place of old. With identity and replace, a package's op is updated in place.
    def same_thing(self, old: Operation, new: Operation) -> bool: ...
    def replace(self, source: str, old: Operation, new: Operation) -> str: ...
```

- A **registry** maps extensions to backends. Plugins can register more (entry point group
  `joinwright.backends`, naming a backend object or a class). For an op, backends for the
  file's extension are asked in order, built-ins first, and the first that `supports` it
  applies it, so plugins add file types and ops but don't replace built-in ones.
- **`remove`** takes out what `apply` put in, and nothing else: the comments of what's next to it, a list or
  table that becomes empty, and comments that joinwright didn't write all stay. The op may name only some of the
  names of an import, or a key of a table. An edit of a backend without `remove` is left by `prune`, with
  that as the reason. **`still_uses`** then says whether the file still uses what the edit imported or
  defined, and `prune` puts it back if so.
- If no backend supports an op for a file type, the engine raises an error listing the
  backends that were tried.
- Backends work on text with `\n` line endings; the engine reads and writes files.
- **Anchors and code ops are shared** (`joinwright.anchors`, `InsertInto`, `AppendToList`):
  each backend documents what each anchor means in its language and doesn't support
  anchors it doesn't know ([ADR-0015](decisions/0015-anchors-and-code-ops.md)).
- **Python (libcst)** preserves formatting and comments. Phase 3. libcst is imported only
  when a plan has an edit. Syntax errors are reported with Python's own parser's position
  and message.
- **Config formats** (tomlkit, JSON, ruamel.yaml) edit structured data, preserving comments
  and key order. Phase 5. YAML is an optional extra. They share the rules for `SetKey` and
  `AppendToArray`, and check every edit by parsing the result with a strict parser and
  comparing it, as data, with what the edit should give
  ([ADR-0019](decisions/0019-config-ops.md)). TOML uses tomlkit, validated with
  `tomllib`. JSON is parsed with the standard library and written back by splicing only
  the values that changed; YAML is written by ruamel.yaml before and after the edit, and
  only the lines that differ are carried over into the file; if they can't be, or the
  edit would change a value shared through a YAML anchor, it's a `ConflictError`
  ([ADR-0020](decisions/0020-json-and-yaml-backends.md)). An edit's diff is its own
  lines. A YAML anchor
  stays when the edit takes away its last use.
- **Marked regions** work for any text file:
  `# BEGIN joinwright:<id>` … `# END joinwright:<id>`. Phase 5. Markers are found in any
  comment style; new ones are written in the file type's syntax (by extension, or name for
  `Dockerfile` and `Makefile`) or the op's `comment=`. The region backend handles every
  file (`extensions = ("*",)`), after the file type's backends. If the file parsed as its
  type, that type's backend checks the result still does; templates that don't parse
  (Helm, cookiecutter) can have regions too ([ADR-0021](decisions/0021-marked-regions.md)).
- **tree-sitter** for other languages, TypeScript first. It parses; joinwright splices text at
  byte offsets and parses the result again. Phase 8, optional extra. `AddImport`
  ([ADR-0026](decisions/0026-typescript-edits-with-tree-sitter.md)), `InsertInto` and
  `AppendToList` work, with the same anchors as in Python
  ([ADR-0027](decisions/0027-what-the-shared-ops-and-anchors-mean-in-typescript.md)).

## 9. Manifest and regeneration safety

Decided in Phase 4: [ADR-0016](decisions/0016-manifest-format.md) (the manifest),
[ADR-0017](decisions/0017-regeneration-rules.md) (re-runs),
[ADR-0018](decisions/0018-status-and-python-api.md) (`status` and the Python API).

`.joinwright/manifest.toml`, committed with the project's code:

```toml
# What joinwright generated in this project, so it can update its own output and
# protect your edits. Written by joinwright; commit it with your code.
version = 1

[[files]]
path = "app/routes/invoices.py"
hash = "sha256:7d2f0c…"      # of the text written, line endings normalized to \n
runs = [{ generator = "route", options = { name = "invoices" } }]

[[edits]]
path = "app/main.py"
op = "InsertInto"
anchor = { kind = "Module" }
position = "end"
code = "app.include_router(invoices.router)"
run = { generator = "route", options = { name = "invoices" } }
```

- Written by `_manifest.py`, read with `tomllib`; entries sorted, no timestamps or versions,
  so a re-run leaves it unchanged. Written in the same all-or-nothing step as the project
  files, only by real runs that change it. An unreadable or newer manifest is an error
  (exit `1`) and is never overwritten.
- **What was there before joinwright** (Phase 11,
  [ADR-0033](decisions/0033-recording-what-was-there-before-joinwright.md)): `adopted = true` if it was there
  whole, or a list of the names or keys that were; `replaced = true` if `--overwrite` put joinwright's version
  in place of the user's. Dependencies don't get one. `version` is 2 only if an entry has either, so that
  0.2.0, which would drop them, says to upgrade.
- **Run key:** the generator and its options, with options at their default left out and
  values written through their type. Options are committed, so they mustn't be secrets.
  Runs of different generators share a file only while its content is identical.
- **Edits** record the code itself (compared by meaning) and the anchor as data. A single
  `def` or `class` is identified by its name, so it can be updated in place. Config edits
  record their key path (`key = ["tool", "ruff", "line-length"]`) and their value as JSON
  in `code`; a `SetKey` is identified by its key ([ADR-0019](decisions/0019-config-ops.md)). A
  `ReplaceRegion` records its region as the anchor (`{ kind = "Region", id = "routes" }`)
  and its content as the code, and is identified by the region
  ([ADR-0021](decisions/0021-marked-regions.md)). Anchors and
  ops from packages are `"package.module:ClassName"` dataclasses with simple fields,
  checked before anything runs.

On a re-run, for each file and edit in the plan:

| Recorded? | On disk | Default |
|---|---|---|
| No | absent / not there | Create or apply it, record it. |
| No | same as the new output | Record it (adopt). |
| No | different (or another definition of the name) | **Conflict**, exit `3`, unless `--overwrite`. |
| Yes | as recorded | Update it to the new output (files of this generator, definitions). |
| Yes | changed by hand, new output differs | **Hand edit**, exit `3`, unless `--overwrite` or `--keep`; reformatting is recognized in the message. |
| Yes | deleted or removed | Skip, warning once (`removed = true`); `--restore` puts it back. |

The full tables (F1–F8, E1–E6) are in ADR-0017. One hand edit or conflict stops the whole
run, listing them all; dry runs stop the same way. The manifest isn't in the diff; the
summary says when it changed. Entries a run no longer produces are marked
`stale = true`. One warning lists them, once, and names `joinwright prune`. It leaves out what was there before
joinwright, and what another entry still covers.

Files that are only a starting point (a decision record) are created with `CreateOnce`, which
records nothing, so none of this applies to them
([ADR-0024](decisions/0024-create-once.md), Phase 7).

**Runs with other options** (Phase 10,
[ADR-0030](decisions/0030-changing-the-options-of-an-earlier-run.md)): a generator's `identity` says
which options make a separate setup. A run first takes over the entries of the earlier runs of its
setup (`_setups.py`), and the table then applies as if they were its own. A value that another setup
of the generator holds is updated with a warning; one that another generator holds, or any other run
of a generator without `identity`, is a conflict naming that run. Whoever wrote a value is the only one
recorded for it. An entry that's marked `stale` and gone is dropped.

**Repeating runs** (Phase 10, [ADR-0031](decisions/0031-repeating-the-recorded-runs.md)):
`joinwright regenerate` repeats the runs that the manifest's entries name (`_repeat.py`). They share one
workspace, so each sees what the ones before it did, and it's committed once, or not at all. A run that
creates a file goes before those that edit it. What the runs know about each other is in a `Batch`
(`_batch.py`): who held what before the first one, who is still to come, and which files were replaced. A
run leaves a value to the run that holds it. Runs that left something to one that then stopped making it,
or whose edits a later run wiped, are repeated once more at the end. `joinwright forget` drops a run's
entries, and changes nothing else, unless it's given `--prune`.

**Removing what's no longer generated** (Phase 11,
[ADR-0032](decisions/0032-removing-whats-no-longer-generated.md)): `joinwright prune` (`_prune.py`) removes the
stale entries that are still as recorded, and `joinwright forget --prune` does it for a whole run, without its
generator. It compares names, keys and files with every other entry (`_overlap.py`), and removes only what
none of them needs and what wasn't there before. Statements go before the imports they use, and files last,
with the folders that become empty. What it leaves is listed with the reason, and stays recorded, apart from
dependencies and what has `replaced`, which are listed once. `--keep PATH` drops the entries of a file, so
that it's the user's. It uses the same workspace as a run, so it's one step, or none.

**Replacing what changed** (Phase 11,
[ADR-0034](decisions/0034-when-a-changed-statement-replaces-the-old-one.md)): before a new statement or
requirement is added, `Regeneration` looks for the entry it's a new version of: from the same run, op,
anchor and position, no longer in the plan, still in the file as recorded, and the only one. The
backend's `same_thing` says whether two statements are about the same thing, and its `replace` puts one where the
other is. Imports are compared name by name instead: the names that this run imported from elsewhere, and
no longer does, are taken out, and any other clash is a conflict.

**Operations from packages** (Phase 11,
[ADR-0038](decisions/0038-updating-a-packages-operations-in-place.md)) are matched by their identity if the backend has
`identity` and `replace`, and go the way of a `SetKey` from there. Where joinwright's own have `replace=True`, `_in_place` calls the
backend's `replace`, and checks the result with `apply`. A plan that sets one identity twice fails before anything runs.
Records are only turned back into a package's operations if its module is imported, so runs, `status` and `prune` load the
installed backends first.

A definition is updated where it is. Once all of a plan's edits are made, `_put_in_order` in the engine gives each
backend's `in_order` the file before and after, and it moves the definitions that now need something below them, or
says why they can't move. `backends/_order.py` has the rule, and `_python_order.py` and `_typescript_order.py` what a
statement defines and needs in each language. Only built-in backends have `in_order` so far, so it isn't in `EditBackend`.

**Comments** (Phase 11, [ADR-0037](decisions/0037-comments-that-someone-added-to-a-definition.md)): a backend's `update`
gives the file with the new version of a definition or statement, the comments and regions that would be lost, and
the code that the manifest then has. `Regeneration` decides whether to write it, stop or leave it. `backends/_comments.py`
has the rules, for every language, and `_python_replace.py` and `_typescript_replace.py` find and write the comments. As
with `in_order`, only built-in backends have it.

**Checks** (Phase 11, [ADR-0035](decisions/0035-checks-for-ci-and-pre-commit.md)): `joinwright status --check`
exits with `3` if something was changed or removed by hand, or can't be checked, and says why it can't. What a
run has marked as removed or as no longer generated passes. `joinwright regenerate --check` is a dry run that
exits with `1` if a file would change, or if something is newly no longer generated. `.pre-commit-hooks.yaml`
offers the first one as a hook.

**Files that change during a run** (Phase 11,
[ADR-0036](decisions/0036-files-that-change-during-a-run.md)): the workspace keeps the bytes it read.
`commit()` compares them with the disk once the temporary files are written, right before it replaces or deletes
anything. If a file it's about to change is different, nothing is written.

A 3-way merge (base = last generated, ours = disk, theirs = new output) is on the
[roadmap](roadmap.md), not in the first release.

## 10. Generators and discovery

Decided in Phase 2: [ADR-0006](decisions/0006-generator-api.md) (API),
[ADR-0007](decisions/0007-options-to-cli-flags.md) (options),
[ADR-0008](decisions/0008-generator-discovery.md) (discovery),
[ADR-0009](decisions/0009-project-local-generators-without-opt-in.md) (project-local).

- `@generator(name, options=OptionsDataclass, description=..., templates=...)` returns a
  `Generator` object. There's no global registry.
- Discovery order (a later source wins a name clash, with a warning):
  1. built-in generators shipped with joinwright (examples only),
  2. installed packages: each `joinwright.generators` entry point names one `Generator`
     object, and its name is the generator name,
  3. project-local generators: every top-level `Generator` in
     `<project>/.joinwright/generators/*.py`, loaded **without an opt-in** (`--no-local`
     skips them, and the project's formatter commands too, but not generators from installed
     packages, which come from the environment rather than the project).
- The project root is the current directory or `--project`; parent directories aren't
  searched.
- `list` warns about every clash and broken package; `show NAME` and `run NAME` only about
  NAME, and `run` says which generator it used. A package that fails to import is skipped
  with a warning.
- Templates are found in the `templates/` directory next to the generator's module, so
  packaged generators carry their own templates.
- Options come from a dataclass. Fields map to `--kebab-case` flags: `str`, `int`, `float`,
  `bool` (`--x/--no-x`), `Path`, `Enum` (by value), `list[str]` (repeated flag), and
  `T | None`. Unsupported types and reserved names are errors when the decorator runs.

## 11. CLI

Decided in Phase 2 ([ADR-0010](decisions/0010-cli-behavior-and-output.md)); real sessions,
generated from runs, are in the [showcase](showcase.md).

```
joinwright list [--project PATH] [--no-local]              # NAME, DESCRIPTION, SOURCE table
joinwright show <generator> [--project PATH] [--no-local]  # description, source and options
joinwright run <generator> [opts] [--dry-run] [--project PATH] [--no-local] [--no-format] [--debug]
joinwright run <generator> [opts] [--overwrite|--keep] [--restore]  # Phase 4, ADR-0017
joinwright regenerate [<generator> [opts]] [run's flags]   # repeat the recorded runs (Phase 10, ADR-0031)
joinwright forget [--all] [--project PATH] <generator> [opts]  # drop a recorded run (Phase 10)
joinwright forget --prune [--dry-run] <generator> [opts]  # and remove what it made (Phase 11, ADR-0032)
joinwright prune [PATH…] [--keep PATH] [--dry-run] [--project PATH]  # remove what's no longer generated (Phase 11)
joinwright regenerate --check [<generator> [opts]]  # exit 1 if something is out of date (Phase 11, ADR-0035)
joinwright status [--check] [--project PATH]  # recorded files and edits vs disk (Phase 4, ADR-0018; --check: ADR-0035)
joinwright new-generator <name>         # scaffold a project-local generator (ADR-0025)
```

- `run` writes by default and prints a summary of created and modified files; `--dry-run`
  prints the diff and writes nothing.
- Each generator is a subcommand of `run`; its options dataclass becomes its flags
  ([ADR-0007](decisions/0007-options-to-cli-flags.md)). `joinwright run --help` lists the
  generators.
- `--no-local` runs none of the project's own code: no project-local generators and no
  formatter commands from its `[tool.joinwright.format]`
  ([ADR-0009](decisions/0009-project-local-generators-without-opt-in.md)). `--no-format`
  only turns formatting off.
- `regenerate`'s generators are subcommands too, with the same flags, but none is required: options that
  aren't given stay as recorded. `forget` takes the run as `regenerate` prints it, so its own flags come
  before the generator's name.
- `new-generator` creates a working generator, its template and tests in `.joinwright/`. It
  records nothing in the manifest, never replaces a file, and stops if the project already has
  a generator of that name ([ADR-0025](decisions/0025-new-generator.md)). It takes `--dry-run`,
  `--project`, `--no-local`, `--no-format` and `--debug`.
- Results go to stdout, messages (summaries, warnings, errors) to stderr.
- Errors are printed without a traceback unless `--debug`, followed by a hint with the
  next step when there is one.
- Color only on a terminal and without `NO_COLOR`.

Exit codes:

| Code | Meaning |
|---|---|
| `0` | Success, or nothing to change. |
| `1` | Error (bad generator, missing anchor, I/O failure, ...). |
| `2` | Usage error: unknown option, missing or invalid argument, unknown generator name. The Unix and Click convention. |
| `3` | Conflicts or hand edits blocked the run (see §9). |

## 12. Errors

All exceptions derive from `joinwright.errors.JoinwrightError`. Each carries a message that
names the file, the op and the anchor involved, and where possible what was found instead.
The CLI prints these without a traceback (unless `--debug`).

```
JoinwrightError
├── InvalidPathError (also a ValueError)   bad plan path, or one that escapes the project
├── PlanError                              plan can't run as written (e.g. Render, no templates)
│   └── UnsupportedOperationError          no backend supports an op; lists those tried
├── BackendError                           an edit backend from a package can't be loaded
├── ParseError                             a file the plan edits doesn't parse (line, column)
├── AnchorError                            an anchor names something an op can't use
│   ├── AnchorNotFoundError                no match; suggests close names or lists what's there
│   └── AmbiguousAnchorError               several matches, with their line numbers
├── TemplateError                          template syntax error or undefined variable
│   └── TemplateNotFoundError              suggests close matches and lists what's available
├── ConflictError                          would overwrite content joinwright doesn't own
│   └── HandEditError                      would overwrite a hand edit to joinwright's output (Phase 4)
├── NotApplicableError                     an edit that doesn't suit the project; left out with a warning
├── ManifestError                          .joinwright/manifest.toml is invalid or newer (Phase 4)
├── WorkspaceError                         unreadable, non-UTF-8, directory, parent is a file
│   └── WriteError                         writing to disk failed, or a file changed during the run
├── FormatError                            a configured formatter failed or is misconfigured
├── GeneratorError
│   ├── GeneratorDefinitionError           bad name or options class, raised by @generator
│   ├── GeneratorNotFoundError             unknown name; suggests a close one
│   ├── GeneratorLoadError                 the generator exists but couldn't be loaded
│   └── GeneratorFailedError               the generator's own code raised; has the location
└── OptionsError (also a ValueError)       unknown, missing or invalid options
```

The CLI maps `ConflictError` to exit code `3`, and `GeneratorNotFoundError` and
`OptionsError` to `2` (§11); everything else is `1`. Errors may carry a `hint`: a short
next step for CLI users, printed on its own line
([ADR-0010](decisions/0010-cli-behavior-and-output.md)). `GeneratorFailedError.location`
says where in the generator's own file it failed (`path, line N, in function`).

## 13. Testing strategy

- **Coverage gate:** ≥ 95% line **and** branch coverage, enforced in CI. Exclusions need a
  comment saying why. Configured in `pyproject.toml` (`[tool.coverage.*]`), with `--cov` in
  pytest's default options so plain `uv run pytest` runs the gate. For partial runs (one
  test file), pass `--no-cov`. CI also writes the coverage table to the job summary.
- **Unit tests** for every op × backend, including: happy path, anchor missing, anchor
  ambiguous, already-applied (idempotency), formatting/comment preservation.
- **Property tests** (Hypothesis) for idempotency and for "apply then re-parse succeeds".
- **Golden/snapshot tests** for rendered output and diffs, stored as files under
  `tests/snapshots/`, updated only deliberately: run `JOINWRIGHT_UPDATE_SNAPSHOTS=1 uv run
  pytest` and review the changes. The files are marked `-text` in `.gitattributes`, so
  their bytes are compared exactly.
- **CLI tests** via the CLI library's test runner against temporary fixture projects.
- **Generator tests**, joinwright's own and other authors', use `joinwright.testing` (Phase 7,
  [ADR-0023](decisions/0023-testing-helpers.md)): `Project` runs a generator in a temporary
  project, with `assert_idempotent` and `python()`; `assert_snapshot` compares text with a file.
  A project-local generator's tests go in `.joinwright/tests/`
  ([ADR-0025](decisions/0025-new-generator.md)).
- **Showcase test:** the examples in `showcase.md` (from Phase 2), `authoring.md` (from Phase 7) and
  the README (from Phase 9) are generated by a script from real runs and files in `examples/`, and
  CI fails if a document is out of date.
- **Type checking:** mypy strict on `src` and `tests`. **Lint/format:** ruff.

## 14. Dependencies

Keep the core small. Heavier or niche support goes in extras.

| Dependency | Needed for | Where |
|---|---|---|
| `jinja2` | templates | core |
| `libcst` | Python edits | core |
| `tomlkit` | TOML edits (reading `pyproject.toml` uses the stdlib's `tomllib`) | core |
| `click` ([ADR-0002](decisions/0002-cli-library.md)) | CLI | core |
| `ruamel.yaml` | YAML edits | extra `yaml` |
| `tree-sitter` + language grammars | other languages | extra per language, e.g. `typescript` |

## 15. Open questions

Track questions here until they are decided; then move the answer into the relevant
section and, if significant, an ADR.

- None right now. *(The identity of an inserted snippet was settled in Phase 4,
  [ADR-0016](decisions/0016-manifest-format.md).)*

