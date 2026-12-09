# 0021: Marked regions: found in any comment style, added if missing, owned like other edits

- **Status:** Proposed
- **Date:** 2026-12-09
- **Phase:** 5

## Context

Design §8 promised marked regions for any text file, `# BEGIN joinwright:<id>` …
`# END joinwright:<id>`, "comment syntax per extension", and design §6 listed
`ReplaceRegion(path, region_id, content)` as the "marker-based fallback for any text
file". The plan adds "a fallback setting" for the comment syntax. Neither says:

- what happens when the file has no region with that id yet;
- what happens to content already in a region that joinwright didn't write;
- where the comment syntax of a file type joinwright doesn't know comes from;
- which backend handles a region in a file that has its own backend (`.py`, `.toml`),
  or in one without an extension (`Dockerfile`);
- how a region is recorded in the manifest.

Regions are for files joinwright can't edit by structure: a `Dockerfile`, a `Makefile`, a
README, or a block of code a generator owns whole. The roadmap's license-header example
puts one at the top of every source file.

## Decision

**`ReplaceRegion(path, region_id, content, *, position="end", comment=None,
replace=False)`.**

- **Markers are found in any comment style.** A line is a marker if it contains
  `BEGIN joinwright:<id>` or `END joinwright:<id>`, so `-- BEGIN joinwright:x`,
  `<!-- BEGIN joinwright:x -->` and a marker a user wrote with a note after it are all
  found. The comment syntax is needed only to write new markers.
- **A missing region is added** with its markers at the end of the file, or the start
  with `position="start"` (after a `#!` line or an XML declaration), set apart from the
  rest by a blank line. So a generator doesn't need the user to place markers first.
- **An empty region is filled**: markers a user put where the content should go.
- **Other content is a `ConflictError`** unless `replace=True`, like `SetKey` and
  `InsertInto` (ADR-0019, ADR-0015). With the manifest, a re-run replaces content it
  wrote, and stops on content changed by hand (ADR-0017): a region is owned like any
  other edit. Markers removed by hand mean the region was removed; `--restore` adds it
  again.
- **The content is indented as the `BEGIN` marker is**, so a region can sit inside a
  class or a YAML mapping. It's compared with that indentation taken off.
- **Comment syntax by file type**, from the extension, or the name for `Dockerfile`,
  `Makefile` and the like: `#`, `//`, `--`, `%`, `;`, `..` (reStructuredText),
  `<!-- -->` (HTML, XML, Markdown, SVG), `/* */` (CSS). **The fallback is the op's
  `comment=` argument**: a line comment's prefix, or a block comment's start and end. A
  file type with no known syntax and no `comment=` is a `PlanError` saying to pass one,
  unless the markers are already there. JSON is a `PlanError` whatever the arguments: it
  has no comments.
- Markers broken by hand (a `BEGIN` without an `END`, or a region marked twice) are a
  `ConflictError` with the line numbers. Content can't contain markers, so regions don't
  nest.

**One backend for every file.** The region backend's `extensions` are `("*",)`. The
registry asks the backends for a file's type first, then those for every file, which
aren't listed as "tried" in errors for other ops. Packages can register `"*"` too.

**The file type's backend checks the result.** The engine validates an edited file with
the backend that edited it and the one for its type, before and after the edit. A region
whose content breaks a Python file is a `ParseError` that names the op's content ("the
edited file doesn't parse as a python file"), not a bug in a backend.

**In the manifest**, the region is the edit's anchor and its content is the code:

```toml
[[edits]]
path = "README.md"
op = "ReplaceRegion"
anchor = { kind = "Region", id = "testing" }
code = """
Run the tests with `uv run pytest` and `npm test`.
"""
```

The `comment` argument is recorded in the anchor when it's given, since the op can't be
applied without it; `position` isn't, since it doesn't change an existing region. A
region is identified by its id, so new content updates it in place. Status and the
hand-edit list name it `region 'testing'`.

## Alternatives considered

- **A missing region as an error**, so the user always places the markers: explicit, but
  every generator would need a manual first step, and the license-header example couldn't
  work. Filling markers a user placed still works.
- **Replacing any content**, as the op's name suggests: then the manifest couldn't tell a
  hand edit from a removed region, and a first run would overwrite content it never
  wrote. `replace=True` and `--overwrite` do it when wanted.
- **A project setting for comment syntax** (`[tool.joinwright.regions]`), as "a fallback
  setting" might mean: the generator, not the project, knows what file it writes, and a
  setting would have to reach the backend, which only sees text. It can be added later
  if users need to override the table.
- **Markers matched in the file type's syntax only**: stricter, but a marker in another
  style, or with a note after it, would be missed and a second region added.
- **A `Region` anchor for `InsertInto`**: anchors are interpreted by each language's
  backend; regions are text, the same in every file.
- **A new manifest field for the region id**: the `anchor` table already holds "where",
  and the glossary already counts a marked region as an anchor.

## Consequences

- Any text file can be edited, with the same safety on re-runs as structured edits.
- Regions in Python, TOML or YAML files are checked by those backends, so a region can't
  leave one unparsable; `.py` files are formatted as other edits are (ADR-0012).
- The comment table will need entries as users meet new file types; `comment=` covers
  them meanwhile.
