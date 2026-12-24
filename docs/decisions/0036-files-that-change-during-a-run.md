# 0036: Files that change during a run

- **Status:** Accepted (maintainer decisions in PR #35)
- **Date:** 2026-12-24
- **Phase:** 11

## Context

joinwright reads files, works in memory and writes at the end
([ADR-0005](0005-project-paths-text-and-writes.md)). A file saved in an editor in between is overwritten
without a word. With a formatter configured, that window is as long as the formatter takes.

## Decision

Right before writing, joinwright compares the files it's about to write or delete with what it read. If one
has changed, appeared or gone, it stops with exit `1` and writes nothing:

```
Error: app/main.py changed while joinwright was running.
Nothing was written. Run it again.
```

- That includes the manifest, so two runs at once are caught too.
- It applies to every command that writes: `run`, `regenerate`, `prune`, `forget` and `new-generator`.

## Alternatives considered

- **Lock files.** Editors don't respect them, and a lock left behind blocks the next run.
- **Merge the change.** That's the 3-way merge, which is on the roadmap.
- **Exit `3`**, as for hand edits. Those need a decision; this only needs another run.

## Consequences

- A moment between the check and the write remains, too short to close without locks.
- A file that a run only read, and doesn't write, isn't checked.
