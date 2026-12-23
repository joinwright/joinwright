# 0029: The public API and what stays stable in 0.x

- **Status:** Accepted (maintainer decisions in PR #29)
- **Date:** 2026-12-23
- **Phase:** 9

## Context

0.1.0 is the first release people will build on. Until now, nearly every module had a public name, so
anything in `joinwright.manifest` or `joinwright.engine` looked as usable as `joinwright.run`. And
"0.x releases may change the API" is all we said about what an upgrade can break.

## Decision

### What's public

- **Python:** the names in `__all__` of these six modules, and their documented parameters and
  attributes. Import them from there.

  | Module | For |
  |---|---|
  | `joinwright` | Writing and running generators and plans |
  | `joinwright.ops` | The operations |
  | `joinwright.anchors` | Where in a file an edit goes |
  | `joinwright.errors` | The exceptions |
  | `joinwright.testing` | Testing generators |
  | `joinwright.backends` | Writing an edit backend: `EditBackend` |

- **The command line:** the commands, their flags and exit codes, and which output goes to stdout.
- **Files and names:** `.joinwright/generators/`, the `templates/` folder next to a generator's file,
  `[tool.joinwright.format]`, the region markers, the entry point groups `joinwright.generators` and
  `joinwright.backends`, and the extras `yaml` and `typescript`.

Every other module now starts with `_`, e.g. `joinwright._engine`. Older ADRs use the names from
before. `tests/test_public_api.py` lists the public names, and fails if a public function takes or
returns a joinwright type that isn't public. `tests/snapshots/public-api.txt` has their parameters,
defaults and fields, so changing one shows up in the diff.

So `Formatter`, `OnHandEdit` and `GeneratorFunction` are now exported from `joinwright`: public
signatures use them. `BackendRegistry` and `ENTRY_POINT_GROUP` are no longer in
`joinwright.backends`, and `Generator` no longer has `module_file` and `default_templates_dir`.

### What an upgrade can change

- **A patch release** (0.1.0 to 0.1.1) breaks nothing public. It has fixes, and may add things.
- **A minor release** (0.1 to 0.2) can remove or change something public, but only after a minor
  release in which the old way still worked, with a `DeprecationWarning` that says what to use
  instead. pytest shows these warnings. If the old and the new way can't both work, the change comes
  without that step. Either way it's under **Breaking** in the changelog, with what to do.
- **The manifest:** every release reads the manifests of all earlier ones, from 0.1.0 on. An older
  joinwright may refuse a newer manifest, and says to upgrade. So every change to the format, a new
  field included, raises the manifest's `version`: without that, an older joinwright calls the field
  unknown and says to fix the file. Only a minor release raises it, or a patch release would stop
  everyone in a team who hasn't upgraded yet. A new op or anchor doesn't raise it: an older joinwright
  shows its records as `unknown kind`, and keeps them
  ([ADR-0016](0016-manifest-format.md)).

Some changes that look harmless count as breaking:

- a new flag for `joinwright run`, because a generator's option may already use the name;
- a new named parameter of `ops.Render`, because every keyword is a template variable today, and the
  parameter would silently take one;
- a new required member of `EditBackend`; new members are optional;
- changed Jinja2 settings, or an op that writes something else for the same input, unless that fixes
  a bug;
- no longer supporting a Python version.

### What can change at any time

- Anything whose name, or module's name, starts with `_`.
- The wording of messages, hints and warnings, and the layout of what the command line prints for
  people. Catch the exception type, not its text.
- New fields with a default, on results such as `Result`, and new, more specific exceptions that
  derive from the ones raised today.
- How to construct `Context`, `Generator`, `Result`, `Kept`, `Skipped` and `FileChange`: joinwright
  creates them.
- What `new-generator` creates, and the built-in `license` generator, which is an example.

## Alternatives considered

- **Promise nothing until 1.0**, as Semantic Versioning allows. Then a package of generators has to
  pin an exact version, and two such packages in one project soon can't agree on one.
- **Break things in any minor release, without a deprecation.** That's less work, but every package
  would have to require `joinwright<0.2`, and a project could upgrade only once all its packages had.
  With the step in between, `joinwright>=0.1` is nearly always enough.
- **Keep the modules public and list the supported ones in the docs.** Editors complete imports from
  whatever is there, and few people check a list first.
- **Move everything private into one `joinwright._internal` package.** It says the same with longer
  import paths.
- **Also export `discover`, `load_formatter` or `status`.** Nobody has asked, and adding a name later
  is easy, while removing one isn't.

## Consequences

- We advise generator packages to depend on `joinwright>=0.1` without an upper limit, and to fix each
  `DeprecationWarning` their tests show. That isn't a guarantee: a change where the old and the new way
  can't both work comes without a warning, and can break them.
- When the manifest's format first changes, a manifest written by 0.1.0 becomes a test file.
- Renaming something public takes two minor releases.
- Plans run with `execute()` can't use the project's configured formatter, only one passed to them.
  `joinwright.run()` uses it.
