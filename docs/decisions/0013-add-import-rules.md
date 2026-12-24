# 0013: When an import is already there, and where new ones go

- **Status:** Accepted (maintainer decision in PR #9)
- **Date:** 2026-12-08
- **Phase:** 3
- **Extended by:** [ADR-0034](0034-when-a-changed-statement-replaces-the-old-one.md) (imports that change what
  a name means)

## Context

`AddImport` must be idempotent: it does nothing if the import is already there. Design
§15 asked how to treat `import x`, `from x import y` and aliases when deciding that. Where
a new import goes, and how names join an existing statement, also affects every diff it
produces.

## Decision

**API.** `AddImport(path, module, names=())`. Without names it adds `import module`;
with names, `from module import names`. Aliases are written as in Python:
`AddImport(p, "numpy as np")`, `AddImport(p, ".models", ["User as U"])`. Relative modules
(`"."`, `"..models"`) need names. Invalid modules or names (including keywords and `*`)
are a `PlanError` when the op is created.

**Already there** means a module-level import statement binds the same name to the same
thing:

| Requested | Satisfied by | Not by |
|---|---|---|
| `import os` | `import os`, `import os as os`, `import sys, os` | `import os.path`, `from os import path` |
| `import numpy as np` | `import numpy as np` | `import numpy` |
| `from app import x` | `from app import x`, `from app import (y, x)`, `from app import x as x` | `import app`, `from app import *`, `from app import x as y`, `from .app import x` |

- Only statements directly in the module body count, not imports inside `if
  TYPE_CHECKING:`, `try` or functions: those may not run, or bind a local name.
- Each name of a from-import is checked on its own; only the missing ones are added.
- Comparison is on the parsed statement, so formatting, parentheses and comments don't
  matter (this keeps re-runs no-ops after a formatter, [ADR-0012](0012-formatting-edited-files.md)).

**Placement.**

- Missing names are added to the **first** module-level `from module import ...` of the
  same module (not a star import), at the end, in its existing style: one line, or one
  name per line with or without a trailing comma. Comments stay with their names.
- Otherwise a new statement goes **after the last import at the top** of the file (after
  the docstring, `from __future__` and any other imports before the first other
  statement). With no imports at the top it goes after the docstring, or after the header
  comments (shebang, encoding, license), separated from the code below by a blank line.
- A new `from __future__ import ...` always goes **first**: directly after the docstring
  (or the shebang and header comments), before any other import or code, since Python
  rejects it anywhere else. Neither libcst nor `ast.parse` catches a misplaced one; only
  the compiler does. *(Fixed in review of PR #9.)*
- Imports aren't sorted. Sorting is the project's job (e.g. ruff's isort rules), and
  reordering a user's imports would touch lines the plan didn't ask to change.

## Alternatives considered

- **Treat `import app` as providing `app.x`.** It doesn't bind `x`, and generated code
  that uses `x` would fail.
- **Count `from app import *`.** Whether it provides `x` depends on `app.__all__`;
  adding an explicit import is harmless and clearer.
- **Count imports anywhere in the file** (in `if` blocks, functions). An import under
  `if TYPE_CHECKING:` doesn't exist at runtime, so code that needs it would break.
- **Insert in sorted order.** Every project sorts differently (isort profiles, ruff
  settings); appending gives a predictable one-line diff, and a configured formatter or
  linter can sort.

## Consequences

- `import numpy` next to `import numpy as np` is possible if a generator asks for both;
  that's what was asked.
- Generators that want sorted imports rely on the project's tooling.
