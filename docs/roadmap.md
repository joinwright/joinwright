# joinwright roadmap

What comes after the [implementation plan](plan.md). Nothing here is scheduled. Items move
into a plan (with phases and PRs) when picked up.

Add items here whenever something worth doing later comes up, rather than growing the
current phase.

## Generators

Most of these become a **source** (reads some input into a model) plus a **generator**
(turns the model into a plan), built on the core. Each would likely ship as its own package,
e.g. `joinwright-sqlalchemy`.

| Idea | Input | Output | Core features it leans on |
|---|---|---|---|
| **License headers** (a showcase example) | License kind, copyright holder and year | The short boilerplate comment (e.g. Apache-2.0's "Licensed under the Apache License…") at the top of every source file, in the right comment syntax, kept in a marked region | `ReplaceRegion` / `InsertInto`, idempotency across many files, hand-edit detection when someone changes a header |
| **Database → whole stack** | Live Postgres/SQLite schema, or SQLAlchemy models | ORM models, Pydantic schemas, CRUD routes, test fixtures | Regeneration safety after migrations |
| **JSON samples → types** | A few example API responses | Pydantic models, TypedDicts or dataclasses, with optional fields, unions and enums inferred from differences between samples | Re-running as samples are added |
| **State machine spec → code** | YAML/DSL of states and transitions | State class, transition table, Mermaid diagram, tests covering every transition | Multi-file plans |
| **Test scaffolding** | A Python module's signatures and type hints | pytest skeletons, Hypothesis strategies, fixtures | `InsertInto` to add tests for new functions only |
| **Fakes from interfaces** | Protocols / ABCs / client classes | In-memory fakes that record calls and keep state | Regenerating when the interface changes |
| **Decorator → CLI / API** | Functions marked `@cli` or `@api` | A Typer/Click CLI, FastAPI routes, a client SDK | Generated code that is readable and type-checkable |
| **One model, many languages** | One type definition | Matching Python, TypeScript, Go and SQL types | Several backends in one plan |
| **Python → TypeScript client** | FastAPI/Flask routes | A typed TypeScript client, without an OpenAPI step | TypeScript backend |
| **Contract → code** | An OpenAPI, GraphQL or protobuf definition | Types, clients and server stubs, probably with one package per format | Regenerating when the contract changes |
| **Protocol / file format → parser** | Declarative description of a format | Parser, serializer, property-based tests | Render + test generation |
| **Generators by example** | Two existing similar modules (e.g. `users/` and `orders/`) | An inferred generator: `generate like users → invoices` | Plan inspection; outputs a generator definition |
| **Boilerplate → generator suggestions** | A repository and its Git history | A ranked list of repeated code that's worth a generator | None yet; could feed *Generators by example*, which needs you to know the modules already |
| **Codemods from examples** | A before/after code pair | A reusable rewrite rule | Python backend, beyond insertion |

**Shared input models**: several of these need the same model of entities, fields and relations, whether it's read from a
database, Pydantic models or JSON samples. Sources are only a convention today ([design](design.md)), so extract a shared
package once two generators need it, not before.

## Engine and backends

- **3-way merge on regeneration**: base = last generated, ours = disk, theirs = new output,
  instead of only keep/overwrite.
- **More languages via tree-sitter**: Go, Rust, Java, C#, as community or first-party extras.
- **Edit backends chosen by filename**: the registry goes by a path's extension, so a package can't
  register for `Dockerfile`, `Makefile` or `Justfile`, which have none, or for `Dockerfile.dev` without
  taking every `.dev` file. It can declare `extensions = ("*",)` and check the name in `supports()`
  ([ADR-0021](decisions/0021-marked-regions.md)), but then `prune` calls its `validate()` for every
  file it takes an edit out of, `equivalent()` can be asked about other files without getting their path,
  a region edit in a `Dockerfile` isn't checked with it, and the "no edit backend handles…" error doesn't
  mention it.
  Likely an optional `filenames`, e.g. `("Dockerfile", "Dockerfile.*")`: a new required member would be
  breaking ([ADR-0029](decisions/0029-the-public-api-and-what-stays-stable-in-0-x.md)). To settle: what
  wins if an extension matches too (`Dockerfile.py`); whether case matters; how errors name these files;
  and that `ReplaceRegion` keeps working on them. Worth adding once a real backend package has tried the
  workaround. *(Found while planning `joinwright-docker`)*
- **TypeScript interfaces and object literals**: anchors or ops to add a property to an
  `interface`, an `enum` or an object (`export const routes = { … }`), which the shared anchors
  don't reach ([ADR-0027](decisions/0027-what-the-shared-ops-and-anchors-mean-in-typescript.md)).
- **A newer TypeScript grammar**: the official `tree-sitter-typescript` has had no release since
  November 2024, and fixes for `export type *`, variance annotations and `import("m").B<T>` are
  open as pull requests there. A candidate is
  [inth3shadows/tree-sitter-typescript](https://github.com/inth3shadows/tree-sitter-typescript),
  a fork that its README says is maintained and checked against `tsc`; nobody has tried it here
  yet. Revisit when the official grammar has a release, or the fork is on PyPI with wheels. The
  gaps are listed in [ADR-0026](decisions/0026-typescript-edits-with-tree-sitter.md) (from #25's
  review).
- **Delete and move ops** with manifest awareness.
- **Executable files**: `CreateFile` and `Render` can't mark a file as executable, so a generated
  script or Git hook needs a manual `chmod +x`, and Git skips hooks without it. To settle: the API (a
  keyword of `Render` is a template variable today,
  [ADR-0029](decisions/0029-the-public-api-and-what-stays-stable-in-0-x.md)); whether the manifest
  and `status` track the mode, which would change the manifest's format; what the diff shows; and
  Windows. *(Found with `project-kit`)*
- **More dependency-aware config ops**: `AddDependency` for `package.json`, and raising the
  version or adding extras to a requirement that's there, which `AddDependency` leaves
  alone ([ADR-0022](decisions/0022-add-dependency.md)). Also `RemoveKey`, and appending
  tables to TOML arrays of tables (`[[tool.mypy.overrides]]`). `package.json` came up in real use:
  generators for web projects need a separate `npm install -D …`, because `SetKey` conflicts when
  the project already has another version. *(Found with `project-kit`)*
- **A new TOML key and the comment above the next table**: `AppendToArray` that creates an array, or a new
  top-level key, can end up below a comment that's about the table after it. *(Found in the review of #36)*
- **Comments inside a config value**: if someone adds a comment inside a TOML or YAML list that `SetKey` wrote, and the
  generator changes the list, the comment is dropped without a word.
  [ADR-0037](decisions/0037-comments-that-someone-added-to-a-definition.md) is about functions, classes and the like,
  and doesn't cover it. *(Found while planning #42)*
- **Comments that libcst drops**: at the end of a Python file, below its last indented block, a comment that's indented less
  than the block but not at the margin is lost by any edit of the file, if another one like it or a line of only
  spaces follows. [ADR-0037](decisions/0037-comments-that-someone-added-to-a-definition.md#what-it-doesnt-see) has an
  example. An idea: if what libcst parsed doesn't give back the same text, stop with an error and don't write the file.
  To settle: in a few such files only spaces in blank lines are lost, which shouldn't stop a run. *(Found with random
  tests while building #42)*
- **A changed `namespace` in TypeScript**: if a generator changes one that it inserted, the new version is added next to the
  old one. Nothing ever points to the old one: there's no "no longer generated" warning, and `prune` leaves it. The
  same name can be declared more than once, so it can't simply be replaced by name. *(Found while building #43)*
- **Checking a package's `apply()` after the first insert**: the contract says that applying an operation to its own output
  changes nothing, but that's only checked after `replace()`. A backend that forgets the newline at the end of a file
  writes a broken line, and the next run says that someone removed it. *(Found in the review of #45)*
- **Comments that `--overwrite` drops when several statements become fewer**: if one `InsertInto` had `const a = 1;` and
  `const b = 1;`, and the generator now makes only `const a = 2;`, it's a conflict. Its hint offers `--overwrite`, without
  naming a comment that someone put in one of them. Python does the same. *(Found in the review of #43)*
- **Comment syntax for regions as a project setting**: a `[tool.joinwright.regions]`
  table mapping file types to comment syntax, for types the built-in table doesn't know,
  so generators needn't pass `comment=` ([ADR-0021](decisions/0021-marked-regions.md)).
- **JSONC and multi-document YAML**: edit JSON with comments and trailing commas
  (`tsconfig.json`, VS Code settings), and YAML files with several `---` documents
  (Kubernetes manifests), choosing the document by a key. Comments came up in real use: Vite's
  `tsconfig.app.json` and `tsconfig.node.json` have them, so `AppendToArray` can't edit those files.
  *(Found with `project-kit`)*
- **A warning when a changed statement was also changed by hand**: if the user changes `lim = L()` to
  `lim = L(5)`, and the generator changes it to `lim = L(100)`, both are in the file, and the user's value no
  longer counts. Leaving their line alone is right, but nothing says so. It's the same for a
  requirement, such as `httpx>=1.5` and `httpx>=2`. *(Found in the review of #38)*
- **A TypeScript `function` that becomes a `const`**: `const g = () => 1` isn't there from the start, as a function is,
  so an `x = g()` above it fails when the file runs. It should be a conflict if something above uses it. Today it's
  updated without a warning, as in 0.2.0, though TypeScript's own compiler reports it ("used before its
  declaration"). [ADR-0034](decisions/0034-when-a-changed-statement-replaces-the-old-one.md#what-it-doesnt-see)
  lists it as not seen. *(Found while building #41, decided in its review)*
- **The old version of a class member**: `size = 1` changes to `size = n`, with a new `n = 2` above it, so both
  are in the class. If anything in the file has `.size`, `prune` says that the file uses it, and keeps the old
  one for good, since it only looks for a newer version outside classes. It's harmless: the later one wins.
  *(Found in the review of #38)*
- **More for `regenerate`**: the command from
  [ADR-0031](decisions/0031-repeating-the-recorded-runs.md) has no function for Python,
  no way to set an option back to "not given" or an empty list, and no way for a generator to say that an
  option was renamed.
- **Testing upgrades of a generator**: helpers in `joinwright.testing` that run an old version, make hand edits, run the new
  version, also with other options, and check what was updated, kept or refused. Today a test can run two versions one
  after the other with `Project.run`, but has to check each file itself, and `Project` has no `regenerate` or `prune`. To
  settle: how a test gets the old version, from recorded output or an installed release.
- **A formatter's own configuration, changed in the same run**: if a run sets ruff's line length and
  also writes Python files, they're formatted with the old length, and the next run formats them
  again: the commands read their configuration from disk. *(Found in the review of #31)*
- **Generated files that other generators edit**: if `route` adds a line to an `app/main.py` that
  another generator created, that generator's next run says the file was changed by hand. Make the
  recorded edits again on the new version instead. It needs the text as it was generated, like the
  3-way merge. Today the message only names the other run, and
  `regenerate --overwrite` makes the edits again. *(Found while planning Phase 10)*
- **`forget` with the options in any order**: it only finds a run if its options are given in the order they're
  recorded in: `h --log --name a`, and not `h --name a --log`. The error lists the right form. *(Found in the
  review of #36)*
- **Options kept out of the manifest**: let a generator mark an option (a token, a
  password) as not recorded, since run keys are committed. To settle: `regenerate` can't repeat a run
  without the value, so it has to be given again, and such an option can't be in `identity`.
- **Binary files**: ops that create or copy non-text files (images, fonts). Today every
  file is UTF-8 text.
- **Case-insensitive file systems and hard links**: recognize `README.md` and `readme.md`
  (on macOS/Windows defaults) or two hard links as the same file, as is already done for
  symlinks.
- **Watch mode**: re-run a generator when its source input changes.
- **Plan composition**: one generator calling another and merging their plans.
- **Helper modules for project-local generators**: let files in `.joinwright/generators/`
  import shared code next to them (today the directory isn't on `sys.path`).
- **Acknowledged overrides**: let a generator declare the one it deliberately replaces,
  e.g. `@generator("license", replaces="builtin")`, so an expected override doesn't warn on
  every `run` ([ADR-0008](decisions/0008-generator-discovery.md)) while an unexpected one
  still does. Worth adding if the warnings prove noisy in practice.
- **Template overrides**: let a project replace a template of an installed generator without
  rewriting the generator, e.g. with a file in
  `.joinwright/templates/<generator>/router.py.j2`. A generator's templates hold its
  author's opinions (what a new route returns), which a project may not share. To settle:
  which variables a template can count on, so an update of the package doesn't break an
  override; how `run` says an override is used; and that `--no-local` skips them. Suggested
  while writing the `fastapi-router` generator (Phase 6).
- **Lazy/partial runs**: only regenerate what an input change affects. That needs a record of what each
  run reads, which would also let `regenerate` put a run after the ones whose files it reads
  ([ADR-0031](decisions/0031-repeating-the-recorded-runs.md)).

## Integrations

- **Copier/Cookiecutter interop**: run joinwright generators after project creation, or
  import a Cookiecutter template as a generator.
- **MCP server / agent API**: expose `list`, `show`, dry-run and apply so AI coding agents can
  use generators instead of writing boilerplate by hand.
- **Editor integration**: run a generator from VS Code / an LSP code action, with the diff
  shown before applying.
- **Many projects at once**: find the projects that use a generator, run `regenerate` in each, open or update a pull request
  per project, and report conflicts and hand edits in one place. It could be a package of its own that builds on
  `regenerate --check`. Worth it once someone has several projects to keep in sync, such as those made with `project-kit`.

## Project and community

- **Docs site** (e.g. MkDocs Material) with an API reference, published from CI. For 0.1.0 the docs
  stay Markdown on GitHub: there are few pages, they link to each other and to the examples, and CI
  keeps their output current. Worth it once people look for a reference of every parameter, or need
  the docs of an older version.
- **PyPI organization** for `joinwright` once there are several packages.
- **Generator registry/index** page listing known third-party generators.
- **Contributor guide** and issue templates.
