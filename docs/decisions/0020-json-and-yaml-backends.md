# 0020: The JSON and YAML backends keep every line the edit doesn't change

- **Status:** Proposed
- **Date:** 2026-12-08
- **Phase:** 5

## Context

ADR-0019 settled the config ops and their rules for every format; the TOML backend keeps
the file's layout because tomlkit does. The plan asks for JSON with the standard library,
"preserving indentation and key order", and YAML with ruamel.yaml as an optional extra.

Neither library keeps a file as it was:

- **`json`** keeps key order, and `json.dumps(indent=...)` can match a file's
  indentation, but it writes every array over several lines, escapes non-ASCII
  characters, and rewrites numbers (`1.0`, `1E5`) and escapes (`é`). A file written
  by `JSON.stringify` round-trips; one formatted by Prettier, or by hand, often doesn't, so
  adding a script would reformat lines the edit didn't touch.
- **ruamel.yaml** keeps comments, key order and quotes, but writes a whole file with one
  indentation. Tried on a GitHub Actions workflow, a Compose file and an mkdocs file, it
  re-indented all three; the mkdocs file indents its two sequences differently, so no one
  setting round-trips it.

A generator's edit should show up in the diff as the lines it adds, not a reformatted file.

## Decision

**JSON: parse with the standard library, write back by splicing.** The edit is made on
plain data (`json.loads`), through the shared rules. Then a small parser of valid JSON
finds where each value is in the text, and only the values that changed are rewritten;
every other byte stays. New items follow the layout around them:

- one per line at their siblings' indentation in an object or array written over several
  lines, after the same separator; on the same line, with the file's separators (`", "`,
  `":"`), in one written on one line;
- a new object or array is written over several lines, as `JSON.stringify(value, null,
  indent)` and npm write them, with the file's indentation step (spaces or a tab); inside
  one written on one line, on one line;
- an empty `{}` or `[]` gets its first item on its own line in a file written over several
  lines;
- strings are written as they are, not escaped to ASCII;
- with duplicate keys, the last one counts, as for `json.loads`.

A file with comments (JSONC, e.g. `tsconfig.json`) isn't valid JSON: it's a parse error
whose hint says joinwright doesn't edit JSONC yet.

**YAML: ruamel.yaml, carrying over only the edit's lines.** The file is written by
ruamel.yaml twice, before and after the edit, with the indentation found in the file. The
lines that differ are carried into the file as it was, each between lines that ruamel.yaml
writes as they are in the file. If they can't be placed (they're in a part written in a
layout ruamel.yaml doesn't reproduce), two other sequence indentations are tried; if
none works, the file is written as ruamel.yaml writes it. The data check (ADR-0019)
applies either way, so the result always has the right data; only the layout of other
lines can change, in that last case.

- New mappings and sequences are block style, or flow style (`{a: 1}`, `[a, b]`) inside
  flow style. A string appended next to strings that all have the same quotes, or
  replacing a quoted string, gets those quotes.
- An empty file is an empty mapping. A file with more than one document (`---`) is a
  conflict: joinwright doesn't edit those.
- **ruamel.yaml is the optional extra `yaml`**, as design §14 planned: it's imported only
  when a YAML file is edited. Without it, the edit is a `BackendError` ("Editing ci.yml
  needs ruamel.yaml, which isn't installed.") with the install command as the hint,
  raised when the plan's files are checked, before anything is applied.

The backends are built in for `.json`, and `.yaml` and `.yml`, with or without the
extra; the TOML and Python backends are unchanged.

## Alternatives considered

- **JSON with `json.dumps(indent=...)`**, as the plan said: simplest, and exact for
  `JSON.stringify`'s layout, but it reformats every other file it touches. The splicer
  is about 200 lines, and the data check guards it.
- **A JSON library that keeps layout:** there's none in the standard library, and a new
  core dependency for JSON alone isn't worth it.
- **YAML written as ruamel.yaml writes it**, with the indentation guessed from the file:
  right for files with one consistent layout, but it re-indents the rest of other files,
  and moves comments' columns.
- **Refusing a YAML edit that can't be carried over**: never reformats, but makes some
  real files uneditable; writing it as ruamel.yaml does, with the data checked, and the
  diff shown by a dry run, is more useful.
- **Our own YAML splicer**, like JSON's: YAML's grammar is far larger, and ruamel.yaml
  already handles quoting, flow style and comments.

## Consequences

- An edit's diff is its own lines in nearly every JSON and YAML file.
- In the rare YAML layouts ruamel.yaml can't reproduce around the edit, other lines are
  reformatted; the dry run shows it. A YAML file with several documents can't be edited.
- JSONC and YAML files with several documents are on the roadmap.
- `ruamel.yaml` is in the dev dependency group too, so the tests and the showcase run the
  YAML backend; one test runs without it.
