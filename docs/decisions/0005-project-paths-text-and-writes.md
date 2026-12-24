# 0005: Project paths, text handling and writes

- **Status:** Accepted
- **Date:** 2026-12-07
- **Phase:** 1
- **Extended by:** [ADR-0036](0036-files-that-change-during-a-run.md) (files that change during a run)

## Context

Generators are trusted code (design §1), but a mistake in one, or a symlink in the target
project, shouldn't make joinwright read or write outside the project. Generated text also
has to round-trip cleanly: a re-run must see its own output as unchanged (idempotency), on
any platform. A failed run shouldn't leave the project half written.

## Decision

**Paths in plans:**

- Relative to the project root, with forward slashes on every platform. Backslashes,
  absolute paths (including Windows drive letters), empty paths, NUL characters and paths
  ending in `/` are rejected with `InvalidPathError`.
- Paths are normalized (`./a//b` → `a/b`). `..` is allowed only if the result stays inside
  the project.
- When a file is read or written, symlinks are resolved. If the real path is outside the
  project, it's an `InvalidPathError`. A symlink to a file inside the project is followed,
  and the write goes to its target, so the link is kept.
- Files are tracked by their **real path** (symlinks resolved, relative to the project).
  Two plan paths that reach the same file, such as `real.txt` and a link `link.txt` to it,
  share one in-memory entry. Writing different content through the second path is a
  `ConflictError` that names the link, and writing the same content is a no-op. Results
  and diffs name the real path. *(Added in review of PR #4. Before this, each path had its
  own entry and the last write silently won.)*

**Text:**

- Files are UTF-8. Anything else is a `WorkspaceError`; joinwright doesn't guess encodings.
  A byte order mark is kept.
- In memory, line endings are `\n`. Any run of `\r` right before `\n` counts as part of the
  line ending, so normalizing is idempotent. A changed file is written back with the style
  of its first line ending; new files use `\n`. Unchanged files are never rewritten.

**Writes:**

- Every changed file is first written to a temporary file in the same directory, then all
  the temporary files are renamed over their targets. If any temporary write fails, the
  temporary files and any directories created for them are removed, and no project file
  changes.
- If a rename fails partway, the error says how many files were already written. A full
  rollback is not attempted.
- Existing files keep their permission bits. New files get `0o666` minus the umask, like
  any other new file.

## Alternatives considered

- **Accept platform-native paths (`Path` objects, backslashes on Windows).** Plans would no
  longer be portable, and the manifest (Phase 4) needs one canonical spelling per file.
- **Reject all symlinks.** Safer, but monorepos and some tools use in-project symlinks
  legitimately.
- **Raise an error whenever a plan reaches one file through two paths.** Simpler, but it
  would reject harmless plans that write the same content through both names, and tracking
  by real path catches the harmful case anyway.
- **Detect and preserve mixed line endings per line.** Much more complex for a rare case;
  a mixed file is normalized only if an operation actually changes it.
- **Full rollback when a rename fails** (keep backups of the originals). More moving parts
  for a failure that's very unlikely once all the temporary files were written. Can be
  revisited.

## Consequences

- Binary files can't be created or edited. If that's needed later, it's a separate op (see
  the roadmap).
- Files changed on disk between reading and writing are not detected yet; the manifest
  (Phase 4) covers the important case of hand edits.
- Aliases that symlink resolution doesn't see are not unified: hard links, and paths that
  differ only in case on a case-insensitive file system (the macOS and Windows default).
  See the roadmap.
- Diffs are computed from the normalized `\n` text, but each content line ends the way
  the file is written: `FileChange` has a `newline` field (`"\n"` or `"\r\n"`), and the
  diff of a `\r\n` file has `\r\n` content lines, as `git diff` gives. Diffs then apply
  with `git apply` to both kinds of file (tested). A file with mixed line endings is
  written with its first style throughout, so its diff may not apply to the original.
  *(Phase 3 (3/3); until then, `\r\n` diffs didn't apply.)*
