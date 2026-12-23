"""The TypeScript edit backend (tree-sitter, the typescript extra): AddImport."""

import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from joinwright import Plan, execute, generator, ops
from joinwright._cli import main
from joinwright.backends._tree_sitter import Splice, Tree
from joinwright.backends._typescript import TypeScriptBackend
from joinwright.backends._typescript_syntax import parse
from joinwright.errors import (
    BackendError,
    ConflictError,
    HandEditError,
    ParseError,
    PlanError,
    UnsupportedOperationError,
)
from joinwright.testing import Project

backend = TypeScriptBackend()


def _apply(source: str, module: str, *names: str, path: str = "src/app.ts") -> str:
    """Add the import, check the result parses, and that doing it again changes nothing."""
    op = ops.AddImport(path, module, names)
    result = backend.apply(source, op)
    backend.validate(result, path)
    assert backend.apply(result, op) == result, "AddImport isn't idempotent"
    return result


# --- the op ----------------------------------------------------------------------------


def test_the_op_keeps_modules_that_arent_python() -> None:
    op = ops.AddImport("a.ts", "@scope/pkg/x.js", ["default as X", "type  User as  U", "$el"])
    assert op.names == ("default as X", "type User as U", "$el")
    assert op.aliased_names == (("default", "X"), ("type User", "U"), ("$el", None))
    assert ops.AddImport("a.ts", "node:path as path").module_alias == "path"
    assert ops.AddImport("a.ts", "./polyfills").module_alias is None


@pytest.mark.parametrize(
    ("module", "names"),
    [
        ("", []),
        ("a b", []),
        ("a as b as c", []),
        ("m", [""]),
        ("m", ["a, b"]),
        ("m", ["a as b as c"]),
    ],
)
def test_the_op_rejects_what_cant_be_recorded(module: str, names: list[str]) -> None:
    with pytest.raises(PlanError, match=r"^AddImport 'a\.ts': invalid (module|name) "):
        ops.AddImport("a.ts", module, names)


@pytest.mark.parametrize(
    ("module", "names", "message"),
    [
        ("'./m'", [], r"invalid module \"'\./m'\"; write it as in the import, without quotes"),
        ("m", ["default"], r"'default' needs a name to import it as, e\.g\. 'default as config'"),
        ("m", ["a-b"], r"invalid name 'a-b'; expected e\.g\. 'User', 'User as U' or 'type User'"),
        ("m", ["a b"], r"invalid name 'a b'"),
        ("m", ["1a"], r"invalid name '1a'"),
        ("m", ["class"], r"'class' would import 'class', which can't be a name"),
        ("m", ["a as new"], r"'a as new' would import 'new', which can't be a name"),
        ("m as *", [], r"'m as \*' would import '\*', which can't be a name"),
    ],
)
def test_names_typescript_doesnt_allow(module: str, names: list[str], message: str) -> None:
    with pytest.raises(PlanError, match=message):
        backend.apply("", ops.AddImport("a.ts", module, names))


# --- a new statement -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("module", "names", "expected"),
    [
        ("./m", ["a", "b as c"], 'import { a, b as c } from "./m";\n'),
        ("react", ["default as React"], 'import React from "react";\n'),
        ("react", ["default as R", "type FC", "a"], 'import R, { type FC, a } from "react";\n'),
        ("react", ["default as A", "default as B"], 'import A, { default as B } from "react";\n'),
        ("./m", ["type A", "type B as C"], 'import type { A, B as C } from "./m";\n'),
        ("./m", ["type default as D"], 'import type { default as D } from "./m";\n'),
        ("node:path as path", [], 'import * as path from "node:path";\n'),
        ("./polyfills", [], 'import "./polyfills";\n'),
    ],
)
def test_each_form(module: str, names: list[str], expected: str) -> None:
    assert _apply("", module, *names) == expected
    described = backend.describe(ops.AddImport("a.ts", module, names))
    assert described == expected.removesuffix(";\n")


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # After the last import at the top, and a comment on its line.
        (
            'import { a } from "a";\nimport b from "b"; // why\n\nrun();\nimport { c } from "c";\n',
            'import { a } from "a";\nimport b from "b"; // why\nimport { x } from "x";\n\nrun();\n'
            'import { c } from "c";\n',
        ),
        (
            'import { a } from "a"; run();\n',
            'import { a } from "a";\nimport { x } from "x"; run();\n',
        ),
        # No imports: after the header, with the code's own comment left on the code.
        ("run();\n", 'import { x } from "x";\n\nrun();\n'),
        (
            "/* License */\n\n/** Runs. */\nrun();\n",
            '/* License */\n\nimport { x } from "x";\n\n/** Runs. */\nrun();\n',
        ),
        (
            "#!/usr/bin/env node\nrun();\n",
            '#!/usr/bin/env node\nimport { x } from "x";\n\nrun();\n',
        ),
        # Comments that only work at the top stay there.
        (
            "// @ts-nocheck\n// Runs.\nrun();\n",
            '// @ts-nocheck\nimport { x } from "x";\n\n// Runs.\nrun();\n',
        ),
        (
            '/// <reference types="node" />\nrun();\n',
            '/// <reference types="node" />\nimport { x } from "x";\n\nrun();\n',
        ),
        # Directives come first.
        (
            '"use client";\n\nexport const a = 1;\n',
            '"use client";\n\nimport { x } from "x";\n\nexport const a = 1;\n',
        ),
        ('"use client";\nrun();\n', '"use client";\n\nimport { x } from "x";\n\nrun();\n'),
        ('"use client";\n', '"use client";\n\nimport { x } from "x";\n'),
        # Files without code.
        ("// Nothing yet.\n", '// Nothing yet.\n\nimport { x } from "x";\n'),
        ("\n", 'import { x } from "x";\n'),
        ("\ufeffrun();\n", '\ufeffimport { x } from "x";\n\nrun();\n'),
    ],
)
def test_where_a_new_import_goes(source: str, expected: str) -> None:
    assert _apply(source, "x", "x") == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import a from 'a'\n", "import a from 'a'\nimport { x } from 'x'\n"),
        ("import fs = require('fs');\n", "import fs = require('fs');\nimport { x } from 'x';\n"),
        ("const a = 'a'\n", "import { x } from 'x'\n\nconst a = 'a'\n"),
        ("function f() {}\n", 'import { x } from "x";\n\nfunction f() {}\n'),
        # The type "string" isn't a string, so it has no quotes to follow.
        ("function f(a: string) {}\n", 'import { x } from "x";\n\nfunction f(a: string) {}\n'),
        (
            "function f(a: string) { return 'b'; }\n",
            "import { x } from 'x';\n\nfunction f(a: string) { return 'b'; }\n",
        ),
        # Exports show whether the file uses semicolons, but not those of functions or classes.
        ("export const a = 'a'\n", "import { x } from 'x'\n\nexport const a = 'a'\n"),
        ("export type A = 'a'\n", "import { x } from 'x'\n\nexport type A = 'a'\n"),
        ("export declare const a: 1\n", 'import { x } from "x"\n\nexport declare const a: 1\n'),
        ("export { a } from 'a'\n", "import { x } from 'x'\n\nexport { a } from 'a'\n"),
        ("export class A {}\n", 'import { x } from "x";\n\nexport class A {}\n'),
        (
            "export default function* () {}\n",
            'import { x } from "x";\n\nexport default function* () {}\n',
        ),
        (
            "import f from 'f'\n;[1].map(f)\n",
            "import f from 'f'\nimport { x } from 'x'\n;[1].map(f)\n",
        ),
        (";[1].map(f)\n", 'import { x } from "x"\n\n;[1].map(f)\n'),
        ("export class A {} // a\n", 'import { x } from "x";\n\nexport class A {} // a\n'),
        ("do {} while (a)\n", 'import { x } from "x";\n\ndo {} while (a)\n'),
        ("namespace A {}\n", 'import { x } from "x";\n\nnamespace A {}\n'),
        (
            "export default function () {}\n",
            'import { x } from "x";\n\nexport default function () {}\n',
        ),
    ],
)
def test_quotes_and_semicolons_follow_the_file(source: str, expected: str) -> None:
    assert _apply(source, "x", "x") == expected


def test_jsx_attributes_dont_decide_the_quotes() -> None:
    source = "export const a = <b c=\"d\">{'e'}</b>;\n"
    assert _apply(source, "x", "x", path="a.tsx") == f"import {{ x }} from 'x';\n\n{source}"


@pytest.mark.parametrize("tag", ["@jsxImportSource preact", "@jsx h", "@jest-environment jsdom"])
@pytest.mark.parametrize("form", ["/** {} */", "/**\n * {}\n */", "/*\n * Notes.\n * {}\n */"])
def test_a_pragma_stays_on_top(tag: str, form: str) -> None:
    pragma = form.format(tag)
    assert _apply(f"{pragma}\n// Runs.\nrun();\n", "x", "x") == (
        f'{pragma}\nimport {{ x }} from "x";\n\n// Runs.\nrun();\n'
    )


def test_a_comment_that_only_mentions_a_tag_stays_with_its_code() -> None:
    source = "/**\n * Reads the @jsx tag.\n */\nfunction f() {}\n"
    assert _apply(source, "x", "x") == f'import {{ x }} from "x";\n\n{source}'


def test_tsx() -> None:
    source = "export const f = <T,>(x: T) => <b>{String(x)}</b>;\n"
    assert _apply(source, "x", "x", path="a.tsx") == f'import {{ x }} from "x";\n\n{source}'
    # The same text means something else in a .ts file.
    with pytest.raises(ParseError):
        backend.validate(source, "a.ts")


# --- joining an import that's there ----------------------------------------------------


@pytest.mark.parametrize(
    ("source", "names", "expected"),
    [
        ('import { a } from "m";', ["b", "c as d"], 'import { a, b, c as d } from "m";'),
        ('import { a, } from "m";', ["b"], 'import { a, b, } from "m";'),
        ('import {} from "m";', ["b"], 'import { b } from "m";'),
        ('import { /* none */ } from "m";', ["b"], 'import { b, /* none */ } from "m";'),
        (
            'import {\n  a, // one\n  // end\n} from "m";',
            ["b", "c"],
            'import {\n  a, // one\n  b,\n  c,\n  // end\n} from "m";',
        ),
        (
            'import {\n\ta,\n\tb // two\n} from "m";',
            ["c"],
            'import {\n\ta,\n\tb, // two\n\tc\n} from "m";',
        ),
        ('import {\n  a } from "m";', ["b"], 'import {\n  a, b } from "m";'),
        # Defaults.
        ('import { a } from "m";', ["default as M"], 'import M, { a } from "m";'),
        ('import * as ns from "m";', ["default as M"], 'import M, * as ns from "m";'),
        ('import M from "m";', ["a", "type T"], 'import M, { a, type T } from "m";'),
        ('import M from "m";', ["default as N"], 'import M, { default as N } from "m";'),
        ('import{ a } from "m";', ["default as M"], 'import M, { a } from "m";'),
        ('import*as ns from "m";', ["default as M"], 'import M, *as ns from "m";'),
        # Types.
        ('import { a } from "m";', ["type T"], 'import { a, type T } from "m";'),
        ('import type { A } from "m";', ["type T"], 'import type { A, T } from "m";'),
        (
            'import type { A } from "m";',
            ["b", "type T"],
            'import type { A, T } from "m";\nimport { b } from "m";',
        ),
        # Nothing to join.
        ('import * as ns from "m";', ["a"], 'import * as ns from "m";\nimport { a } from "m";'),
        ('import "m";', ["a"], 'import "m";\nimport { a } from "m";'),
        ('import { a } from "./m";', ["b"], 'import { a } from "./m";\nimport { b } from "m";'),
        (
            'import d from "m" with { type: "json" };',
            ["a"],
            'import d from "m" with { type: "json" };\nimport { a } from "m";',
        ),
    ],
)
def test_names_join_an_import_of_the_module(source: str, names: list[str], expected: str) -> None:
    assert _apply(source + "\n", "m", *names) == expected + "\n"


@pytest.mark.parametrize(
    ("source", "module", "names"),
    [
        ("import {a as b} from 'm'", "m", ["a as b"]),
        ('import { default as M } from "m";', "m", ["default as M"]),
        ('import M from "m";', "m", ["default as M"]),
        ('import { "a" as b } from "m";', "m", ["a as b"]),
        ('import * as ns from "m";', "m as ns", []),
        ('import "m";', "m", []),
        # A value import provides the type too.
        ('import { T } from "m";', "m", ["type T"]),
        ('import type { T } from "m";', "m", ["type T"]),
        ('import { type T } from "m";', "m", ["type T"]),
        ('import type * as ns from "m";\nimport { a } from "n";', "n", ["a"]),
    ],
)
def test_already_there(source: str, module: str, names: list[str]) -> None:
    assert _apply(source, module, *names) == source


@pytest.mark.parametrize("source", ["", 'import { z } from "m";\n'])
@pytest.mark.parametrize("names", [["T", "type T"], ["type T", "T"]])
def test_a_type_and_its_value_are_imported_once(source: str, names: list[str]) -> None:
    assert _apply(source, "m", *names) == _apply(source, "m", "T")


@pytest.mark.parametrize("source", ["", 'import { z } from "m";\n'])
@pytest.mark.parametrize("names", [["a", "b as a"], ["type b as a", "a"]])
def test_two_things_cant_have_one_name(source: str, names: list[str]) -> None:
    with pytest.raises(PlanError, match=r"'(type )?\w.*' and '\w.*' would both be named 'a'"):
        _apply(source, "m", *names)


def test_an_import_that_only_runs_the_module_isnt_implied() -> None:
    assert _apply('import { a } from "m";\n', "m") == 'import { a } from "m";\nimport "m";\n'


@pytest.mark.parametrize(
    ("source", "module", "names", "message", "hint"),
    [
        (
            'import { a } from "z";\n',
            "m",
            ["a"],
            "AddImport 'a.ts': 'a' is already the name of another import, from 'z'",
            "If the new import replaces it, remove the old one from a.ts and run again.",
        ),
        ('import a from "m";\n', "m", ["a"], "another import, from 'm'", "Otherwise, import one"),
        (
            'import fs = require("fs");\n',
            "fs as fs",
            [],
            "another import, from 'fs'",
            "with an alias.",
        ),
        (
            'import { type T } from "m";\n',
            "m",
            ["T"],
            "'T' is already imported from 'm', but only as a type",
            "Remove 'type' from its import in a.ts and run again.",
        ),
    ],
)
def test_a_name_can_only_be_imported_once(
    source: str, module: str, names: list[str], message: str, hint: str
) -> None:
    with pytest.raises(ConflictError) as info:
        backend.apply(source, ops.AddImport("a.ts", module, names))
    assert message in str(info.value)
    assert hint in (info.value.hint or "")


_VALUES = [
    ("const x = 1;", "variable"),
    ("export let x: string;", "variable"),
    ("declare var x: 1;", "variable"),
    ("const { a: x } = y;", "variable"),
    ("const { x } = y;", "variable"),
    ("const { x = 1 } = y;", "variable"),
    ("const [a, ...x] = y;", "variable"),
    ("const [x = 1] = y;", "variable"),
    ("function x() {}", "function"),
    ("export default function x() {}", "function"),
    ("export declare function x(): void;", "function"),
    ("namespace x { export const a = 1; }", "namespace"),
    ("declare namespace x.y { const a: 1; }", "namespace"),
]
_LOCAL_VALUES = [(s, w) for s, w in _VALUES if w == "function" or not s.startswith("export")]
_TYPES = [("interface x {}", "interface"), ("export type x = 1;", "type")]
_BOTH = [
    ("export class x {}", "class"),
    ("abstract class x {}", "class"),
    ("enum x { A }", "enum"),
    ("import x = Foo.Bar;", "import"),
]


@pytest.mark.parametrize(
    ("source", "what", "module", "names"),
    [
        *[(source, what, "m", ["x"]) for source, what in _VALUES + _BOTH],
        *[(source, what, "m", ["default as x"]) for source, what in _VALUES + _BOTH],
        *[(source, what, "m as x", []) for source, what in _VALUES + _BOTH],
        *[(source, what, "m", ["type x"]) for source, what in _TYPES + _BOTH],
        ("namespace x { type A = 1; }", "namespace", "m as x", []),
        # Exported ones can't be merged with an import, which isn't exported.
        ("export const x = 1;", "variable", "m", ["type x"]),
        ("export declare const x: 1;", "variable", "m", ["type x"]),
        ("export const { x } = y;", "variable", "m", ["type x"]),
        ("export namespace x { export const a = 1; }", "namespace", "m", ["type x"]),
        ("export interface x {}", "interface", "m as x", []),
        ("export default interface x {}", "interface", "m as x", []),
        ("export type x = 1;", "type", "m as x", []),
    ],
)
def test_a_name_the_file_declares_is_a_conflict(
    source: str, what: str, module: str, names: list[str]
) -> None:
    with pytest.raises(ConflictError) as info:
        backend.apply(f"// One.\n{source}\n", ops.AddImport("a.ts", module, names))
    article = "an" if what in ("interface", "enum", "import") else "a"
    assert str(info.value) == (
        f"AddImport 'a.ts': the file already has {article} {what} named 'x', on line 2"
    )
    assert info.value.hint == (
        "Rename it in a.ts and run again, or import the new one with an alias."
    )


@pytest.mark.parametrize(
    ("source", "module", "names"),
    [
        *[(source, "m", ["type x"]) for source, _ in _LOCAL_VALUES],
        ("const x = 1;\nexport { x };", "m", ["type x"]),
        # Fine if the module's x isn't a type, which only the module can tell.
        *[(source, "m", ["x"]) for source, _ in _TYPES],
        ("interface x {}", "m as x", []),
        ("type x = 1;", "m as x", []),
        ("export namespace x { type A = 1; }", "m", ["type x"]),
        ("namespace x { type A = 1; }", "m", ["x"]),
        ("declare module x;", "m", ["x"]),
        # Not a declaration of x at the top level.
        ("const { x: a } = y;", "m", ["x"]),
        ("function f() { const x = 1; }", "m", ["x"]),
        ("export { a as x };", "m", ["x"]),
        ('declare module "x" { const x: 1; }', "m", ["x"]),
        ("const x = 1;", "m", ["x as z"]),
        ("const x = 1;", "x", []),
    ],
)
def test_declarations_that_dont_clash(source: str, module: str, names: list[str]) -> None:
    assert source in _apply(source + "\n", module, *names)


# --- parsing ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "place"),
    [
        ('const é = "ü"; const a = ;\n', "line 1, column 24"),
        ("function f() {\n  if (a) {\n}\n", "line 3, column 2"),
    ],
)
def test_a_syntax_error_is_located(source: str, place: str) -> None:
    with pytest.raises(ParseError, match=r"^'src/a\.ts' isn't valid TypeScript, or uses") as info:
        backend.validate(source, "src/a.ts")
    assert str(info.value).endswith(place)
    assert info.value.hint is not None and "Fix the syntax error in src/a.ts" in info.value.hint


def test_other_operations_arent_supported() -> None:
    op = ops.ReplaceRegion("a.ts", "users", "run()")
    assert not backend.supports(op)
    assert backend.describe(op) is None
    with pytest.raises(UnsupportedOperationError, match=r"no handler for ReplaceRegion"):
        backend.apply("", op)


def test_splices_at_one_place_keep_their_order() -> None:
    tree = Tree("aé".encode(), parse("aé", "a.ts").root)
    assert tree.spliced([Splice(3, 3, "!"), Splice(0, 1, "b"), Splice(3, 3, "?")]) == "bé!?"


@pytest.mark.parametrize("missing", ["tree_sitter", "tree_sitter_typescript"])
def test_without_the_typescript_extra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    monkeypatch.setitem(sys.modules, missing, None)
    (tmp_path / "a.ts").write_text("run();\n")
    (tmp_path / "a.py").write_text("")
    plan = Plan([ops.AddImport("a.py", "os"), ops.AddImport("a.ts", "m", ["x"])])
    with pytest.raises(BackendError) as info:
        execute(plan, tmp_path, dry_run=False)
    assert str(info.value) == (
        "Editing a.ts needs tree-sitter and its TypeScript grammar, which aren't installed."
    )
    assert info.value.hint == (
        "Install the typescript extra: pip install 'joinwright[typescript]'"
        " (or uv add 'joinwright[typescript]')."
    )
    assert (tmp_path / "a.py").read_text() == ""


# --- through the engine ----------------------------------------------------------------


@generator("routes")
def routes(opts: object, ctx: object) -> Plan:
    return Plan(
        [
            ops.AddImport("app/main.py", "app.routes", ["users"]),
            ops.AddImport("web/main.ts", "./routes", ["users", "type Route"]),
        ]
    )


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(tmp_path, {"app/main.py": "import os\n", "web/main.ts": 'import "./a";\n'})


def test_one_op_for_python_and_typescript(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    project.assert_idempotent(routes)
    assert project.read("app/main.py") == "import os\nfrom app.routes import users\n"
    expected = 'import { users, type Route } from "./routes"'
    assert project.read("web/main.ts") == f'import "./a";\n{expected};\n'
    # Shown in the file's language, though the manifest records every import one way.
    assert main(["status", "--project", str(project.root)]) == 0
    out = capsys.readouterr().out
    assert "from app.routes import users " in out
    assert f"{expected} " in out
    assert 'code = "from ./routes import users, type Route"' in project.read(
        ".joinwright/manifest.toml"
    )


def test_an_import_removed_by_hand_stays_removed(project: Project) -> None:
    project.run(routes)
    project.write("web/main.ts", 'import "./a";\n')
    result = project.run(routes)
    assert not result.changed_paths
    assert result.warnings == (
        "skipped an edit removed by hand from web/main.ts: import { users, type Route } from"
        ' "./routes". Run with --restore to put it back.',
    )


def test_an_import_changed_by_hand(project: Project) -> None:
    project.run(routes)
    changed = 'import "./a";\nimport { users, type Route } from "./other";\n'
    project.write("web/main.ts", changed)
    with pytest.raises(HandEditError) as info:
        project.run(routes)
    # The reason is given, and --overwrite isn't suggested, since an import can't be replaced.
    assert str(info.value) == (
        "1 edit was changed by hand since joinwright made it, and the new output differs:\n"
        '  web/main.ts: import { users, type Route } from "./routes"\n'
        "    AddImport 'web/main.ts': 'users' is already the name of another import, from"
        " './other'\n"
        "Nothing was written."
    )
    assert info.value.hint == (
        "--overwrite can't replace the ones with a reason below them: change those by"
        " hand and run again, or run with --keep to leave hand edits as they are."
    )
    with pytest.raises(ConflictError, match=r"already the name of another import"):
        project.run(routes, on_hand_edit="overwrite")
    project.run(routes, on_hand_edit="keep")
    assert project.read("web/main.ts") == changed


# --- any file --------------------------------------------------------------------------

_LINES = st.sampled_from(
    [
        "",
        "// note",
        "/** doc */",
        'import { a } from "m";',
        "import { b, } from 'n' // n",
        'import {\n  c, // c\n  d\n} from "m"',
        'import type { T } from "m";',
        'import D from "m";',
        'import * as ns from "n";',
        'import "m";',
        "run()",
        "const s = 'é';",
        "let t: string",
        "interface I {}",
        "const E = 1;",
        "/** @jsx h */",
        "export function f() {}",
    ]
)
_NAMES = st.sampled_from(["a", "b as x", "z", "type T", "type U", "default as D", "default as E"])


@given(
    st.lists(_LINES, max_size=8, unique=True),
    st.sampled_from(["m", "n", "o"]),
    st.lists(_NAMES, max_size=4, unique=True),
    st.booleans(),
)
def test_any_file_keeps_its_other_lines(
    lines: list[str], module: str, names: list[str], newline: bool
) -> None:
    source = "\n".join(lines) + "\n" * newline
    try:
        result = _apply(source, module, *names)
    except ConflictError:
        return
    kept = [line for line in source.splitlines() if line.strip() and "import" not in line]
    lines_after = iter(result.splitlines())
    # In order; a name after "d" gives it a comma.
    assert all(any(after.rstrip(",") == line for after in lines_after) for line in kept)
