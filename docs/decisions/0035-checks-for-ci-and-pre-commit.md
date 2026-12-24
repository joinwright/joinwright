# 0035: Checks for CI and pre-commit

- **Status:** Accepted (maintainer decisions in PR #35)
- **Date:** 2026-12-24
- **Phase:** 11

## Context

`status` always exits with `0` ([ADR-0018](0018-status-and-python-api.md)), and so does
`regenerate --dry-run`, whether or not something would change. So nothing can fail a build when generated
code was changed by hand or is out of date. Those are two questions, and only the second needs the
generators.

## Decision

| | `joinwright status --check` | `joinwright regenerate --check` |
|---|---|---|
| Asks | Did someone change generated code by hand? | Is the project what its generators make now? |
| Runs generators | No | Yes, so they have to be installed |
| For | pre-commit | CI |
| Fails with | `3` | `1` if something is out of date; as `regenerate` does if a run can't be repeated |

Neither writes anything.

- **`status --check` fails for** what was changed by hand, what was removed and no run has noted yet, and
  whatever `status` can't check, since a check that skips things would be misleading. It passes for what's
  marked as removed, and for anything marked as no longer generated, also if it was changed by hand: nothing
  generates it any more, so no run would overwrite the change.
- **`regenerate --check` fails if** a file would change, or if something is newly no longer generated. In the
  second case no file would change, but the project does have something its generators don't make. It passes
  once a run has noted it, as `status --check` does for removals.
- **`regenerate`'s `--check` goes before the generator's name**, like `forget`'s flags, so it can't clash with a
  generator's option.
- **A pre-commit hook in this repository**, `joinwright-status`, runs `joinwright status --check`.
  - It has `pass_filenames: false` and `always_run: true`, since deleting a file or editing the manifest has
    to trigger it too.
  - pre-commit installs it without the generators, which `status` doesn't need. For edits in YAML or
    TypeScript files, the project adds `additional_dependencies: ["joinwright[yaml]"]` or
    `["joinwright[typescript]"]`. Without it, the check fails and says so.

## Alternatives considered

- **One check for both.** It would need every generator installed wherever pre-commit runs.
- **Fail `status` itself.** Surprising for a command that reports (ADR-0018).
- **Fail `regenerate --check` only if a file would change.** It would pass on a project that still has the
  files of something its generators stopped making.
- **`regenerate --check` after the generator's name.** ADR-0029 counts that as breaking.

## Consequences

- A change kept on purpose with `--keep` stays "changed by hand", so the hook fails on every commit. The hook
  is for teams that don't want hand edits at all. Accepting one for good comes with the 3-way merge.
- After a generator stops making something, CI fails until someone runs `regenerate` and commits the manifest.
  `prune` isn't needed for it to pass.
