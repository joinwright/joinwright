"""The Python edit backend (libcst): parsing, validation and AddImport."""

import ast
import textwrap

import libcst
import pytest
from hypothesis import given
from hypothesis import strategies as st

from joinwright import ops
from joinwright._plan import Operation
from joinwright.anchors import Module
from joinwright.backends._python_cst import PythonBackend
from joinwright.errors import ConflictError, ParseError, PlanError, UnsupportedOperationError

backend = PythonBackend()


def _apply(source: str, op: ops.AddImport) -> str:
    """Apply ``op``, check the result parses, and that applying it again changes nothing."""
    result = backend.apply(textwrap.dedent(source), op)
    backend.validate(result, op.path)
    assert backend.apply(result, op) == result, "AddImport isn't idempotent"
    return result


def _imp(module: str, names: list[str] | None = None) -> ops.AddImport:
    return ops.AddImport("app/main.py", module, names or [])


# --- the op ----------------------------------------------------------------------------


def test_add_import_normalizes_its_fields() -> None:
    op = ops.AddImport("./app//main.py", "  numpy   as  np ")
    assert (op.path, op.module, op.names) == ("app/main.py", "numpy as np", ())
    assert (op.module_name, op.module_alias) == ("numpy", "np")
    assert str(op) == "import numpy as np"
    op = ops.AddImport("app/main.py", "app.routes", ["b", "a as  c", "b"])
    assert op.names == ("b", "a as c")
    assert op.aliased_names == (("b", None), ("a", "c"))
    assert str(op) == "from app.routes import b, a as c"
    assert str(ops.AddImport("m.py", "..", ["x"])) == "from .. import x"


@pytest.mark.parametrize(
    ("module", "names", "message"),
    [
        ("app.", [], r"invalid module 'app\.'"),
        ("app..x", [], r"invalid module"),
        ("1app", [], r"invalid module"),
        ("import", [], r"invalid module 'import'"),
        ("a as b as c", [], r"invalid module"),
        ("a as 1", [], r"invalid module"),
        ("", [], r"invalid module ''"),
        ("app", ["x.y"], r"invalid name 'x\.y'; expected e\.g\. 'User' or 'User as U'"),
        ("app", ["class"], r"invalid name 'class'"),
        ("app", ["*"], r"invalid name '\*'"),
        ("app", [3], r"each name must be a str, not 3"),
        (3, [], r"each module must be a str, not 3"),
        ("app as a", ["x"], r"an alias only applies to 'import module'; alias the names"),
        (".models", [], r"relative module '\.models' needs names"),
    ],
)
def test_add_import_rejects_invalid_input(
    module: object, names: list[object], message: str
) -> None:
    with pytest.raises(PlanError, match=message):
        ops.AddImport("app/main.py", module, names)  # type: ignore[arg-type]


def test_add_import_names_must_be_a_list() -> None:
    with pytest.raises(PlanError, match=r"names must be a list of names, not a str; write \['x'\]"):
        ops.AddImport("app/main.py", "app", "x")


# --- where new imports go --------------------------------------------------------------

PLACEMENT = [
    pytest.param("", "import os", "import os\n", id="empty file"),
    pytest.param("x = 1", "import os", "import os\n\nx = 1", id="no trailing newline kept"),
    pytest.param(
        "# just a comment\n", "import os", "# just a comment\nimport os\n", id="only a comment"
    ),
    pytest.param('"""Doc."""\n', "import os", '"""Doc."""\n\nimport os\n', id="only a docstring"),
    pytest.param(
        '''\
        """Doc."""

        x = 1
        ''',
        "import os",
        '''\
        """Doc."""

        import os

        x = 1
        ''',
        id="after the docstring",
    ),
    pytest.param(
        """\
        #!/usr/bin/env python
        # Copyright 2026 Acme

        # The answer.
        x = 42
        """,
        "import os",
        """\
        #!/usr/bin/env python
        # Copyright 2026 Acme

        import os

        # The answer.
        x = 42
        """,
        id="after the header, before the first statement's comment",
    ),
    pytest.param(
        """\
        #!/usr/bin/env python
        # -*- coding: utf-8 -*-
        x = 42
        """,
        "import os",
        """\
        #!/usr/bin/env python
        # -*- coding: utf-8 -*-
        import os

        x = 42
        """,
        id="after a shebang and encoding line",
    ),
    pytest.param(
        """\
        \"\"\"Doc.\"\"\"

        from __future__ import annotations

        import os
        from pathlib import Path  # paths

        # Settings
        DEBUG = False
        """,
        "import sys",
        """\
        \"\"\"Doc.\"\"\"

        from __future__ import annotations

        import os
        from pathlib import Path  # paths
        import sys

        # Settings
        DEBUG = False
        """,
        id="after the last import at the top",
    ),
    pytest.param(
        """\
        import os

        x = 1

        import late
        """,
        "import sys",
        """\
        import os
        import sys

        x = 1

        import late
        """,
        id="only the imports at the top count for placement",
    ),
    pytest.param(
        """\
        if TYPE_CHECKING:
            import os
        """,
        "import os",
        """\
        import os

        if TYPE_CHECKING:
            import os
        """,
        id="imports in an if block don't count",
    ),
]


@pytest.mark.parametrize(("before", "statement", "after"), PLACEMENT)
def test_new_import_placement(before: str, statement: str, after: str) -> None:
    module = statement.removeprefix("import ")
    assert _apply(before, _imp(module)) == textwrap.dedent(after)


# --- when an import is already there ----------------------------------------------------

PRESENT = [
    ("import os", _imp("os")),
    ("import os as os", _imp("os")),
    ("import os, sys", _imp("sys")),
    ("import os.path", _imp("os.path")),
    ("import numpy as np", _imp("numpy as np")),
    ("from app import x", _imp("app", ["x"])),
    ("from app import x as x", _imp("app", ["x"])),
    ("from app import (y, x)", _imp("app", ["x", "y"])),
    ("from app import x\nfrom app import y", _imp("app", ["x", "y"])),
    ("from app import x as y", _imp("app", ["x as y"])),
    ("from . import x", _imp(".", ["x"])),
    ("from ..models import x", _imp("..models", ["x"])),
    ("import os; x = 1", _imp("os")),
]


@pytest.mark.parametrize(("source", "op"), PRESENT, ids=[str(op) for _, op in PRESENT])
def test_already_imported_is_a_no_op(source: str, op: ops.AddImport) -> None:
    assert backend.apply(source + "\n", op) == source + "\n"


NOT_PRESENT = [
    ("import numpy as np", _imp("numpy"), "import numpy as np\nimport numpy\n"),
    ("import numpy", _imp("numpy as np"), "import numpy\nimport numpy as np\n"),
    ("import os.path", _imp("os"), "import os.path\nimport os\n"),
    ("import app", _imp("app", ["x"]), "import app\nfrom app import x\n"),
    ("from app import x", _imp("app"), "from app import x\nimport app\n"),
    ("from app import *", _imp("app", ["x"]), "from app import *\nfrom app import x\n"),
]


@pytest.mark.parametrize(
    ("source", "op", "expected"), NOT_PRESENT, ids=[f"{s} vs {op}" for s, op, _ in NOT_PRESENT]
)
def test_what_does_not_count_as_imported(source: str, op: ops.AddImport, expected: str) -> None:
    assert _apply(source + "\n", op) == expected


# --- adding names to an existing from-import -------------------------------------------

MERGE = [
    pytest.param("from x import a", ["b"], "from x import a, b", id="one line"),
    pytest.param("from x import a as A", ["b as B"], "from x import a as A, b as B", id="aliases"),
    pytest.param(
        "from x import (a,)", ["b"], "from x import (a, b,)", id="one line, trailing comma"
    ),
    pytest.param(
        "from x import a, b",
        ["b", "c", "d"],
        "from x import a, b, c, d",
        id="only the missing names, in order",
    ),
    pytest.param(
        """\
        from x import (
            a,  # first
            b,  # second
        )
        """,
        ["c", "d as e"],
        """\
        from x import (
            a,  # first
            b,  # second
            c,
            d as e,
        )
        """,
        id="one per line with a trailing comma, comments stay put",
    ),
    pytest.param(
        """\
        from x import (
            a
        )
        """,
        ["b"],
        """\
        from x import (
            a,
            b
        )
        """,
        id="one per line, no trailing comma",
    ),
    pytest.param(
        """\
        from x import (
            a  # first
        )
        """,
        ["b"],
        """\
        from x import (
            a,  # first
            b
        )
        """,
        id="one per line, no trailing comma, the comment stays",
    ),
    pytest.param(
        """\
        from x import (a,  # first
                       b)
        """,
        ["c"],
        """\
        from x import (a,  # first
                       b,
                       c)
        """,
        id="aligned under the parenthesis",
    ),
    pytest.param(
        """\
        from x import (
            a,
        )
        """,
        ["b"],
        """\
        from x import (
            a,
            b,
        )
        """,
        id="a single name with a trailing comma",
    ),
    pytest.param(
        """\
        from x import a

        y = 1

        from x import b
        """,
        ["c"],
        """\
        from x import a, c

        y = 1

        from x import b
        """,
        id="the first from-import of the module",
    ),
    pytest.param(
        "import os; from x import a  # comment",
        ["b"],
        "import os; from x import a, b  # comment",
        id="in a line with several statements",
    ),
]


@pytest.mark.parametrize(("before", "names", "after"), MERGE)
def test_missing_names_are_added_to_an_existing_from_import(
    before: str, names: list[str], after: str
) -> None:
    before, after = textwrap.dedent(before), textwrap.dedent(after)
    end = "" if before.endswith("\n") else "\n"
    assert _apply(before + end, _imp("x", names)) == after + end


def test_relative_imports() -> None:
    source = "from . import a\nfrom .models import User\n"
    assert _apply(source, _imp(".", ["b"])) == "from . import a, b\nfrom .models import User\n"
    assert _apply(source, _imp("..", ["c"])) == source + "from .. import c\n"


# --- parsing and validation ------------------------------------------------------------


def test_validate_reports_where_the_syntax_error_is() -> None:
    with pytest.raises(ParseError) as exc_info:
        backend.validate("x = 1\ndef f(:\n    pass\n", "app/main.py")
    assert str(exc_info.value) == (
        "'app/main.py' isn't valid Python: line 2, column 7: invalid syntax"
    )
    assert exc_info.value.hint == "Fix the syntax error in app/main.py and run again."


def test_apply_rejects_invalid_source() -> None:
    with pytest.raises(ParseError, match=r"'app/main.py' isn't valid Python: line 1"):
        backend.apply("import (\n", _imp("os"))


def test_valid_python_that_libcst_cant_parse_is_reported_as_such(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No such syntax is known for libcst 1.9 and Python 3.13, so pretend there is.
    def fail(source: str) -> object:
        raise libcst.ParserSyntaxError(
            "parser error: error at 2:1: unexpected token",
            lines=source.splitlines(keepends=True),
            raw_line=2,
            raw_column=0,
        )

    monkeypatch.setattr(libcst, "parse_module", fail)
    with pytest.raises(ParseError) as exc_info:
        backend.validate("x = 1\ny = 2\n", "app/main.py")
    assert str(exc_info.value) == (
        "'app/main.py' uses syntax that joinwright's Python parser (libcst) doesn't support"
        " yet: line 2, column 1: unexpected token"
    )
    assert exc_info.value.hint is None


def test_byte_order_mark_and_recent_syntax_are_kept() -> None:
    source = '﻿"""Doc."""\n\ntype Alias = int\nprint(t"{Alias}")\n'
    assert _apply(source, _imp("os")) == (
        '﻿"""Doc."""\n\nimport os\n\ntype Alias = int\nprint(t"{Alias}")\n'
    )


class _Other(Operation):
    path = "app/main.py"


def test_supports_only_python_ops() -> None:
    assert backend.supports(_imp("os"))
    assert not backend.supports(ops.CreateFile("app/main.py", ""))
    assert not backend.supports(_Other())
    with pytest.raises(
        UnsupportedOperationError, match=r"python backend has no handler for _Other"
    ):
        backend.apply("", _Other())


# --- properties ------------------------------------------------------------------------

_names = st.sampled_from(["a", "b", "c", "os", "sys"])
_modules = st.sampled_from(["os", "os.path", "app", "app.models", ".", ".models"])
_aliased = st.tuples(_names, st.none() | _names).map(
    lambda pair: pair[0] if pair[1] is None else f"{pair[0]} as {pair[1]}"
)
_statements = st.one_of(
    st.builds(
        lambda m, a: f"import {m.lstrip('.') or 'os'}" + (f" as {a}" if a else ""),
        _modules,
        st.none() | _names,
    ),
    st.builds(
        lambda m, ns: f"from {m} import {', '.join(ns)}",
        _modules,
        st.lists(_aliased, min_size=1, max_size=3),
    ),
    st.builds(
        lambda m, ns: f"from {m} import (\n    {',\n    '.join(ns)},\n)",
        _modules,
        st.lists(_aliased, min_size=1, max_size=3),
    ),
    st.just('"""Docstring."""'),
    st.just("# a comment"),
    st.just(""),
    st.just("x = 1"),
    st.just("def f():\n    import os\n    return os"),
    st.just("if TYPE_CHECKING:\n    from app import a"),
)
_ops = st.one_of(
    st.builds(
        _imp,
        _modules.filter(lambda m: not m.startswith("."))
        | _aliased.map(lambda n: n.replace(" as ", " as _")),
    ),
    st.builds(_imp, _modules, st.lists(_aliased, min_size=1, max_size=3)),
)


def _bound(source: str) -> set[tuple[str, str, str]]:
    """``(module, name, bound as)`` for module-level imports, via the ast module."""
    bound = set()
    for node in ast.parse(source).body:
        if isinstance(node, ast.Import):
            bound |= {("", a.name, a.asname or a.name) for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            bound |= {(module, a.name, a.asname or a.name) for a in node.names}
    return bound


@given(statements=st.lists(_statements, max_size=6), op=_ops)
def test_add_import_is_idempotent_and_adds_exactly_what_is_missing(
    statements: list[str], op: ops.AddImport
) -> None:
    source = "\n".join(statements) + "\n"
    try:
        result = _apply(source, op)
    except ConflictError:  # another import or definition has the name: see test_replace.py
        nodes = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.alias)]
        taken = {node.asname or node.name.partition(".")[0] for node in nodes} | {"x", "f"}
        pairs = op.aliased_names or [(op.module_name, op.module_alias)]
        assert taken & {alias or name.partition(".")[0] for name, alias in pairs}
        return
    if op.names:
        wanted = {(op.module_name, name, alias or name) for name, alias in op.aliased_names}
    else:
        wanted = {("", op.module_name, op.module_alias or op.module_name)}
    before, after = _bound(source), _bound(result)
    assert wanted <= after
    assert after == before | wanted
    if wanted <= before:
        assert result == source


FUTURE = [
    pytest.param(
        "import os\n\nx = 1\n",
        "from __future__ import annotations\n\nimport os\n\nx = 1\n",
        id="before other imports",
    ),
    pytest.param(
        '"""Doc."""\n\nimport os\n',
        '"""Doc."""\n\nfrom __future__ import annotations\n\nimport os\n',
        id="directly after the docstring",
    ),
    pytest.param(
        "#!/usr/bin/env python\nx = 1\n",
        "#!/usr/bin/env python\nfrom __future__ import annotations\n\nx = 1\n",
        id="after a shebang",
    ),
    pytest.param(
        "from __future__ import division\nimport os\n",
        "from __future__ import division, annotations\nimport os\n",
        id="joins an existing one",
    ),
]


@pytest.mark.parametrize(("before", "after"), FUTURE)
def test_future_imports_go_first(before: str, after: str) -> None:
    # ast.parse and libcst accept a late __future__ import; only the compiler rejects it.
    result = _apply(before, _imp("__future__", ["annotations"]))
    assert result == after
    compile(result, "app/main.py", "exec")


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("x = [1,2]  # one\n", "x = [\n    1,\n    2,\n]  # one   \n", True),
        ("﻿x = 1\n", "x = (1)\n", True),
        ("x = 1  # one\n", "x = 1  # two\n", False),
        ("x = 1\n", "x = 1  # new\n", False),
        ("x = 1\n", "x = 2\n", False),
        ("x = (\n", "x = (\n", False),
        ("x = 1\n", "x = (\n", False),
    ],
)
def test_equivalent(a: str, b: str, same: bool) -> None:
    assert PythonBackend().equivalent(a, b) is same


def test_replace_a_definition_in_place() -> None:
    source = "# keep\ndef f():\n    return 1\n\n\nx = 1\n"
    op = ops.InsertInto("a.py", Module(), "def f():\n    return 2\n", replace=True)
    assert PythonBackend().apply(source, op) == "# keep\ndef f():\n    return 2\n\n\nx = 1\n"
    several = ops.InsertInto("a.py", Module(), "def f():\n    pass\ny = 1\n", replace=True)
    with pytest.raises(ConflictError):
        PythonBackend().apply(source, several)


@pytest.mark.parametrize(
    ("op", "identity"),
    [
        (ops.InsertInto("a.py", Module(), "def f():\n    pass\n"), "function 'f'"),
        (ops.InsertInto("a.py", Module(), "@dec\nclass A:\n    pass\n"), "class 'A'"),
        (ops.InsertInto("a.py", Module(), "x = 1"), None),
        (ops.InsertInto("a.py", Module(), "def f(): pass\ndef g(): pass\n"), None),
        (ops.AddImport("a.py", "os"), None),
    ],
)
def test_identity(op: Operation, identity: str | None) -> None:
    assert PythonBackend().identity(op) == identity
