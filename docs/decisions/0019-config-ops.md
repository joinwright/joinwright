# 0019: Config operations and the TOML backend

- **Status:** Accepted (maintainer review of PR #16)
- **Date:** 2026-12-08
- **Phase:** 5

## Context

Phase 5 lets generators edit config files: `pyproject.toml` first, then `package.json` and
YAML in (2/3). The plan names two ops, `SetKey` and `AppendToArray`, and a backend per
format, preserving comments and key order. It doesn't say how a key is named, what
`SetKey` does when the key already has a value, how dicts are written, or what "already
there" means for `AppendToArray`. These choices are shared by every format, so they're
made once, here, with TOML.

## Decision

**The ops** (`joinwright.ops.config`, exported from `joinwright.ops`):

- `SetKey(path, key, value, *, replace=False)` and `AppendToArray(path, key, value)`.
- **Key paths:** `key` is a dotted string (`"tool.ruff.line-length"`) or a sequence of
  keys (`("tool", "setuptools.packages")`) for keys with dots. It's stored as a tuple.
  Keys are never quoted inside the string: there's one way to escape, the sequence.
- **Values are data, not code:** strings, numbers, booleans, lists and dicts with string
  keys, at any depth; checked when the op is made (no `None`, `NaN` or infinity, which
  not every format has). Lists are stored as tuples.
- **`SetKey` doesn't replace a value it didn't set.** The same value is a no-op. A
  different value is a `ConflictError` (exit 3 from the CLI), unless `replace=True`. A
  table on the way that's some other kind of value is always a conflict; tables on the
  way that are missing are created.
- **`AppendToArray` compares as data:** an element equal to the value means it's there.
  `1`, `true` and `1.0` are different values, and so are `"fastapi"` and
  `"fastapi>=0.115"`. A missing array is created. A key that isn't an array is a
  conflict.

**Re-runs** (ADR-0017's rows apply unchanged): a config edit is recorded with its key path
in a new `key` field, and its value as JSON in `code`:

```toml
[[edits]]
path = "pyproject.toml"
op = "SetKey"
key = ["tool", "ruff", "line-length"]
code = "100"
run = { generator = "testing" }
```

Dicts are recorded with their keys sorted, so a generator writing the same dict with its
keys in another order makes the same edit. A `SetKey`'s identity is its key, so when the
generator's value changes, the recorded value is replaced in place (E4, through
`replace=True`), and a value changed by hand is a hand edit (E5). `status` and the
warnings about removed and stale edits name config edits by key and the recorded value
(`tool.ruff.line-length = 100`, `"pytest>=8" in dependency-groups.dev`). The list of hand
edits and conflicts and `--keep`'s warning name a `SetKey` by its key alone
(`pyproject.toml: tool.ruff.line-length`): the value in the file is the user's, and
neither the recorded value nor the new one is.

**The TOML backend** (`backends/config_toml.py`, built in, for `.toml`):

- **tomlkit**, a new core dependency (design §14 already listed it): it's the library that
  keeps a TOML file's comments, order and layout when it changes. Validation uses the
  standard library's `tomllib`, which follows the spec strictly and reports line and
  column.
- New tables become sections (`[tool.pytest.ini_options]`, without empty headings for
  the tables above it), and inline tables inside dotted keys or inline tables. Dicts are
  written as inline tables (`app = {workspace = true}`); to make a section, set the keys
  inside it.
- Arrays keep their layout: one line, or one element per line with its trailing comma
  (an empty array written over several lines gets one element per line, with a trailing
  comma). A string appended next to literal strings (`'a'`) is literal too, when it can
  be, and so is a string replacing one. Arrays of tables (`[[servers]]`) can't be
  appended to yet (a conflict naming them).
- A section replaced by a value (`[tool.x]` by `x = {a = 2}`, with `replace=True`) keeps
  the blank line after it.
- **Every edit is checked as data.** After an edit, the file is parsed with the strict
  parser and compared with the data before the edit plus the change. If anything else
  differs, nothing is written and it's reported as a bug. While building this, a new
  section added under a table written with dotted keys took in the keys after it; that
  case is handled, and the check turns any other like it into an error instead of a
  quietly wrong file. JSON and YAML get the same check.

The rules shared by every format live in `backends/_config.py`; each backend parses and
writes its format and says how to make tables, arrays and values.

## Alternatives considered

- **`SetKey` overwrites** — simpler, and right for keys only joinwright writes, but it
  would quietly change a value someone chose (a line length, a script). A conflict with
  `replace=True` matches `InsertInto` for definitions (ADR-0015, ADR-0017).
- **Key paths as a list only** — unambiguous, but `"project.dependencies"` reads like the
  TOML it names and covers nearly every key. **JSON Pointer** (`/project/dependencies`) is
  a standard, but foreign to TOML and YAML users.
- **Values as code** (TOML text) like `InsertInto`'s code — but the same op has to work
  for TOML, JSON and YAML, so it has to be data.
- **Dicts as sections** — the natural TOML for some tables, but the wrong one for values
  like `tool.uv.sources`, and a dict inside an array has to be inline anyway. One rule is
  easier to predict.
- **Recording the value as TOML** in the manifest — readable, but JSON is the same for
  every format, and its `json.loads` round-trips exactly.

## Consequences

- One op set covers TOML now and JSON and YAML in (2/3), with the same rules.
- `AppendToArray` doesn't understand dependency specifiers: appending `"fastapi"` to a
  list with `"fastapi>=0.100"` adds a second entry. A dependency-aware op is on the
  roadmap.
- There's no `RemoveKey` yet: nothing needed it, and stale config edits stay with a
  warning like other edits until delete ops exist (roadmap).
- tomlkit's spacing when adding to an existing inline table isn't the file's own
  (`{ a = { workspace = true }, b = {c = 1}}`); the result is valid, and the data check
  guarantees it's right.
