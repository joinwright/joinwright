"""Imports in the TypeScript backend (ADR-0026).

What :class:`~joinwright.ops.AddImport` means in TypeScript:

- ``AddImport(path, "./users", ["a", "b as c"])`` is ``import { a, b as c } from "./users"``.
- The name ``default`` is the module's default export, and needs an alias:
  ``["default as React"]`` is ``import React from "react"``.
- ``type`` before a name imports only the type: ``["type User"]``.
- ``AddImport(path, "node:path as path")`` is ``import * as path from "node:path"``, and
  ``AddImport(path, "./polyfills")`` is ``import "./polyfills"``.

An import is already there if an import statement at the top level binds the same name to
the same export of the same module. A type can come from an ordinary import too, but not the
other way around. Unlike in Python, a name can't be imported if the file already uses it, so
these are conflicts:

- a name that's imported from elsewhere, or only as a type;
- a name declared at the top level, if the import and the declaration share a meaning. An
  ordinary import counts as a value, and one with ``type`` as a type. A variable or function is
  a value, an interface or type alias a type, and a class or enum both. ``import x`` next to
  ``interface x`` is let through, since only the module can tell whether ``x`` is a type.
  An exported declaration clashes with a few more imports (ADR-0026).

New imports use the quotes of the file's other imports, and semicolons if those have them.
"""

import re
import textwrap
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from joinwright._plan import Operation
from joinwright.backends._tree_sitter import Splice, Tree, append_items
from joinwright.backends._typescript_syntax import (
    NAMESPACE,
    TYPE,
    VALUE,
    Declared,
    Part,
    declarations,
    end_of_line,
    find_child,
    parts,
    read,
    shows_semicolons,
    start_with_comments,
)
from joinwright.errors import ConflictError, PlanError
from joinwright.ops._imports import AddImport

if TYPE_CHECKING:
    from tree_sitter import Node

__all__ = [
    "Import",
    "ImportedName",
    "add_import",
    "clash",
    "describe",
    "imported_names",
    "imports_of",
    "placeholders",
    "specifiers",
    "statement",
    "swapped",
    "top_of_file",
    "wanted_names",
]

# --- AddImport -------------------------------------------------------------------------

_IDENTIFIER = re.compile(r"[^\W\d][\w$]*|\$[\w$]*")
_TYPE = re.compile(r"type (?=\S)")
# Words that can't name an import. The parser accepts some of them, but tsc doesn't.
_RESERVED = re.compile(
    r"await|break|case|catch|class|const|continue|debugger|default|delete|do|else|enum|export"
    r"|extends|false|finally|for|function|if|implements|import|in|instanceof|interface|let|new"
    r"|null|package|private|protected|public|return|static|super|switch|this|throw|true|try"
    r"|typeof|var|void|while|with|yield"
)
_ALL = "*"  # as the name imported: the module's namespace


@dataclass(frozen=True)
class ImportedName:
    """A name an import statement binds: ``name``, an export of ``module``, as ``local``."""

    local: str
    module: str
    name: str
    type_only: bool = False

    def code(self) -> str:
        """The name as it's written in braces."""
        prefix = "type " if self.type_only else ""
        return prefix + (self.name if self.name == self.local else f"{self.name} as {self.local}")

    @property
    def is_default(self) -> bool:
        """Whether it can be written as ``import local from``, without braces."""
        return self.name == "default" and not self.type_only


def wanted_names(op: AddImport) -> list[ImportedName]:
    """The names ``op`` binds; none for an import that only runs the module."""
    where = f"AddImport {op.path!r}"
    module = op.module_name
    if re.search(r"[\s\"'`\\]", module):
        raise PlanError(
            f"{where}: invalid module {module!r}; write it as in the import, without quotes,"
            " e.g. './users' or '@scope/package'"
        )
    if not op.names:
        alias = op.module_alias
        if alias is None:
            return []
        _check_local(where, op.module, alias)
        return [ImportedName(alias, module, _ALL)]
    names = []
    for text, (name, alias) in zip(op.names, op.aliased_names, strict=True):
        exported = _TYPE.sub("", name, count=1)
        if exported == "default" and alias is None:
            raise PlanError(
                f"{where}: 'default' needs a name to import it as, e.g. 'default as config'"
            )
        if not _IDENTIFIER.fullmatch(exported):
            raise PlanError(
                f"{where}: invalid name {text!r}; expected e.g. 'User', 'User as U' or 'type User'"
            )
        _check_local(where, text, alias or exported)
        names.append(ImportedName(alias or exported, module, exported, type_only=exported != name))
    return _once_each(where, names)


def _once_each(where: str, names: list[ImportedName]) -> list[ImportedName]:
    """``names`` with each local name once: ``T`` and ``type T`` are just ``T``."""
    by_local: dict[str, ImportedName] = {}
    for name in names:
        other = by_local.setdefault(name.local, name)
        if other.name != name.name:
            raise PlanError(
                f"{where}: {other.code()!r} and {name.code()!r} would both be named {name.local!r}"
            )
        if other.type_only:
            by_local[name.local] = name
    return list(by_local.values())


def _check_local(where: str, text: str, local: str) -> None:
    if not _IDENTIFIER.fullmatch(local) or _RESERVED.fullmatch(local):
        raise PlanError(f"{where}: {text!r} would import {local!r}, which can't be a name")


@dataclass(frozen=True)
class Import:
    """An import statement at the top level of the file."""

    node: "Node"
    module: str
    names: tuple[ImportedName, ...]
    clause: "Node | None"  # what's imported: None if it only runs the module
    braces: "Node | None"  # the { ... } in the clause
    type_only: bool  # import type ...
    plain: bool  # not import x = require(...), and without attributes (with { ... })

    @property
    def has_default(self) -> bool:
        """Whether it has a name outside braces."""
        return self.clause is not None and self.clause.children[0].type == "identifier"

    @property
    def only_default(self) -> bool:
        return self.has_default and self.clause is not None and self.clause.child_count == 1


def imports_of(tree: Tree) -> list[Import]:
    """The import statements of a file."""
    return [_import(tree, node) for node in tree.root.children if node.type == "import_statement"]


def _import(tree: Tree, node: "Node") -> Import:
    type_only = find_child(node, "type") is not None
    require = find_child(node, "import_require_clause")
    if require is not None:
        local, string = find_child(require, "identifier"), find_child(require, "string")
        assert local is not None and string is not None
        # Not the same thing as any import AddImport makes, so its "name" matches none.
        bound = ImportedName(tree.text(local), _unquoted(tree, string), "require()", type_only)
        return Import(node, bound.module, (bound,), None, None, type_only, plain=False)
    source = find_child(node, "string")
    assert source is not None  # the only other form of the statement ends in one
    module = _unquoted(tree, source)
    clause = find_child(node, "import_clause")
    names: list[ImportedName] = []
    braces = None
    for child in clause.children if clause is not None else ():
        if child.type == "identifier":
            names.append(ImportedName(tree.text(child), module, "default", type_only))
        elif child.type == "namespace_import":
            local = find_child(child, "identifier")
            assert local is not None
            names.append(ImportedName(tree.text(local), module, _ALL, type_only))
        elif child.type == "named_imports":
            braces = child
            names += [_specifier(tree, item, module, type_only) for item in specifiers(child)]
    plain = find_child(node, "import_attribute") is None
    return Import(node, module, tuple(names), clause, braces, type_only, plain)


def specifiers(braces: "Node") -> list["Node"]:
    """The names in the braces of an import."""
    return [child for child in braces.children if child.type == "import_specifier"]


def _specifier(tree: Tree, node: "Node", module: str, type_only: bool) -> ImportedName:
    name = node.child_by_field_name("name")
    assert name is not None
    alias = node.child_by_field_name("alias") or name
    typed = type_only or node.children[0].type == "type"
    exported = _unquoted(tree, name) if name.type == "string" else tree.text(name)
    return ImportedName(tree.text(alias), module, exported, typed)


def _unquoted(tree: Tree, string: "Node") -> str:
    return tree.text(string)[1:-1]


def add_import(tree: Tree, op: AddImport) -> list[Splice]:
    """The edits that make the import ``op`` describes; none if it's already there."""
    wanted = wanted_names(op)
    imports = imports_of(tree)
    if not wanted:
        if any(i.module == op.module_name and i.plain and i.clause is None for i in imports):
            return []
        return [_new_statement(tree, imports, wanted, op.module_name)]
    bound = {name.local: name for statement in imports for name in statement.names}
    missing = [name for name in wanted if not _is_there(op, name, bound.get(name.local))]
    _check_declared(tree, op, missing)
    splices: list[Splice] = []
    # Names join an import of the same module, if there's one that can take them.
    candidates = [i for i in imports if i.module == op.module_name and i.plain and i.clause]
    default = next((name for name in missing if name.is_default), None)
    taker = next((i for i in candidates if not i.type_only and not i.has_default), None)
    if default is not None and taker is not None and taker.clause is not None:
        start = taker.clause.start_byte
        space = "" if tree.source[start - 1 : start].isspace() else " "  # import{ a } from
        splices.append(Splice(start, start, f"{space}{default.local}, "))
        missing.remove(default)
    types = [name for name in missing if name.type_only]
    type_import = next((i for i in candidates if i.type_only and i.braces), None)
    if types and type_import is not None and type_import.braces is not None:
        # In "import type { ... }", the names don't say "type" themselves.
        codes = [ImportedName(name.local, name.module, name.name).code() for name in types]
        splices += _append_names(tree, type_import.braces, codes)
        missing = [name for name in missing if not name.type_only]
    joining = [name for name in missing if name.name != _ALL]
    if joining:
        codes = [name.code() for name in joining]
        value_import = next((i for i in candidates if not i.type_only and i.braces), None)
        default_import = next((i for i in candidates if not i.type_only and i.only_default), None)
        if value_import is not None and value_import.braces is not None:
            splices += _append_names(tree, value_import.braces, codes)
            joining = []
        elif default_import is not None and default_import.clause is not None:
            end = default_import.clause.end_byte
            splices.append(Splice(end, end, f", {{ {', '.join(codes)} }}"))
            joining = []
    joining += [name for name in missing if name.name == _ALL]
    if joining:
        splices.append(_new_statement(tree, imports, joining, op.module_name))
    return splices


def _is_there(op: AddImport, wanted: ImportedName, found: ImportedName | None) -> bool:
    if found is None:
        return False
    same = (found.module, found.name) == (wanted.module, wanted.name)
    if same and (wanted.type_only or not found.type_only):
        return True
    if same:
        problem = f"{found.local!r} is already imported from {found.module!r}, but only as a type"
        hint = f"Remove 'type' from its import in {op.path} and run again."
    else:
        problem = f"{found.local!r} is already the name of another import, from {found.module!r}"
        hint = (
            f"If the new import replaces it, remove the old one from {op.path} and run again."
            " Otherwise, import one of them with an alias."
        )
    raise ConflictError(f"AddImport {op.path!r}: {problem}", hint=hint)


def _check_declared(tree: Tree, op: AddImport, names: Sequence[ImportedName]) -> None:
    """Check the file doesn't declare any of ``names`` itself.

    Raises:
        ConflictError: if it does, with the same meaning.
    """
    if not names:
        return
    for declared in declarations(tree, tree.root.children):
        for name in names:
            if clash(name, declared):
                article = "an" if declared.what[0] in "aeiou" else "a"
                raise ConflictError(
                    f"AddImport {op.path!r}: the file already has {article} {declared.what} named"
                    f" {name.local!r}, on line {declared.node.start_point[0] + 1}",
                    hint=f"Rename it in {op.path} and run again, or import the new one with"
                    " an alias.",
                )


def clash(name: ImportedName, declared: Declared) -> bool:
    """Whether TypeScript rejects a file that imports ``name`` and has ``declared``."""
    meanings = {TYPE} if name.type_only else {VALUE}
    if name.name == _ALL:
        meanings.add(NAMESPACE)
    return name.local == declared.name and bool(meanings & declared.taken_from_imports)


def imported_names(tree: Tree) -> list[ImportedName]:
    """The names the file's imports bind."""
    return [name for statement in imports_of(tree) for name in statement.names]


def describe(op: AddImport) -> str:
    """The import as TypeScript, e.g. ``import { users } from "./users"``."""
    return statement(wanted_names(op), op.module_name, '"')


def swapped(tree: Tree, old: AddImport, new: AddImport) -> str | None:
    """The text with the statement ``new`` for one that only imports ``old``."""
    found = [i for i in imports_of(tree) if i.plain and list(i.names) == wanted_names(old)]
    if not found:
        return None
    part = next(part for part in parts(tree, tree.root) if part.node.id == found[0].node.id)
    code = statement(wanted_names(new), new.module_name, _quote(tree, found[:1]))
    return tree.spliced([Splice(part.start, part.end, code + _semicolon(tree, [part]))])


def _append_names(tree: Tree, braces: "Node", codes: Sequence[str]) -> list[Splice]:
    return append_items(tree, braces, specifiers(braces), codes)


def statement(names: Sequence[ImportedName], module: str, quote: str) -> str:
    """An import statement, without a semicolon."""
    source = f"{quote}{module}{quote}"
    if not names:
        return f"import {source}"
    if names[0].name == _ALL:
        return f"import * as {names[0].local} from {source}"
    if all(name.type_only for name in names):
        codes = [ImportedName(name.local, module, name.name).code() for name in names]
        return f"import type {{ {', '.join(codes)} }} from {source}"
    default = next((name for name in names if name.is_default), None)
    parts = [] if default is None else [default.local]
    codes = [name.code() for name in names if name is not default]
    if codes:
        parts.append(f"{{ {', '.join(codes)} }}")
    return f"import {', '.join(parts)} from {source}"


# --- a new import statement ------------------------------------------------------------

_DIRECTIVE = "expression_statement"
_TRIVIA = ("comment", "hash_bang_line")


def _new_statement(
    tree: Tree, imports: Sequence[Import], names: Sequence[ImportedName], module: str
) -> Splice:
    """Add an import after the imports at the top of the file."""
    everything = parts(tree, tree.root)
    top = top_of_file(tree)
    last_import = next((p for p in reversed(top) if p.node.type == "import_statement"), None)
    evidence = [last_import] if last_import is not None else everything
    code = statement(names, module, _quote(tree, imports)) + _semicolon(tree, evidence)
    rest = [p for p in everything if p.node.type not in _TRIVIA and p not in top]
    if top:
        end = end_of_line(tree, everything, last_import or top[-1])
        if last_import is not None:
            return Splice(end, end, f"\n{code}")
        # Only directives ("use client"): set the import off with blank lines.
        gap = "" if tree.source[end:].startswith(b"\n\n") or not rest else "\n"
        return Splice(end, end, f"\n\n{code}{gap}")
    if not rest:
        text = tree.source.decode().rstrip()
        return Splice(len(text.encode()), len(tree.source), f"{text and '\n\n'}{code}\n")
    start = start_with_comments(tree, everything, rest[0])
    return Splice(start, start, f"{code}\n\n")


def top_of_file(tree: Tree) -> list[Part]:
    """The directives and imports the file starts with."""
    top: list[Part] = []
    for part in parts(tree, tree.root):
        node = part.node
        if node.type in _TRIVIA:
            continue
        is_directive = (
            node.type == _DIRECTIVE
            and node.children[0].type == "string"
            and not any(p.node.type == "import_statement" for p in top)
        )
        if node.type != "import_statement" and not is_directive:
            break
        top.append(part)
    return top


def placeholders(name: str, content: str, op: Operation) -> Iterator[str]:
    """What stands for a marked region: an import if code for the start of the file goes after
    what the region starts with, or else a function or a method."""
    tree = read(textwrap.dedent(content), op.path)
    statements = [part for part in parts(tree, tree.root) if part.node.type not in _TRIVIA]
    top = top_of_file(tree)
    if tree.problem() is None and top:
        first = top[0].node
        # An import goes above code in the region, but not above a directive.
        if (
            len(top) == len(statements)
            or first.type != "import_statement"
            or not isinstance(op, AddImport)
        ):
            string = find_child(first, "string") or first.children[0]
            quote = tree.text(string)[0]
            yield f"import {quote}{name}{quote}{_semicolon(tree, top)}"
    yield f"function {name}() {{}}"
    yield f"{name}() {{}}"


def _quote(tree: Tree, imports: Sequence[Import]) -> str:
    """The quote character of the last import, or else of the file's first string."""
    if imports:
        string = find_child(imports[-1].node, "string")
        if string is not None:
            return tree.text(string)[0]
    stack = [tree.root]
    while stack:
        node = stack.pop()
        # "string" is also the type's keyword, which isn't a named node. JSX attributes often
        # have quotes of their own.
        if node.type == "string" and node.is_named:
            return tree.text(node)[0]
        if node.type != "jsx_attribute":
            stack.extend(reversed(node.children))
    return '"'


def _semicolon(tree: Tree, evidence: Sequence[Part]) -> str:
    """``";"``, unless the file leaves them out."""
    ends = [
        tree.source[part.start : part.end].endswith(b";")
        for part in evidence
        if shows_semicolons(part.node)
    ]
    return ";" if any(ends) or not ends else ""
