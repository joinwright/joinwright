"""The TypeScript edit backend, built on tree-sitter (ADR-0026).

It needs the ``typescript`` extra: ``pip install 'joinwright[typescript]'``. Without it,
editing a TypeScript file is a :class:`~joinwright.errors.BackendError` saying so, before
anything is changed; nothing else needs it.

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
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from joinwright.backends._tree_sitter import Splice, Tree, append_items
from joinwright.errors import (
    BackendError,
    ConflictError,
    ParseError,
    PlanError,
    UnsupportedOperationError,
)
from joinwright.ops.imports import AddImport
from joinwright.plan import Operation

if TYPE_CHECKING:
    from tree_sitter import Node

__all__ = ["TypeScriptBackend"]

_EXTRA_HINT = (
    "Install the typescript extra: pip install 'joinwright[typescript]'"
    " (or uv add 'joinwright[typescript]')."
)


class TypeScriptBackend:
    """Applies :class:`~joinwright.ops.AddImport` to TypeScript files."""

    name = "typescript"
    extensions = (".ts", ".tsx", ".mts", ".cts")

    def supports(self, op: Operation) -> bool:
        """Return whether this backend implements ``op``."""
        return isinstance(op, AddImport)

    def validate(self, source: str, path: str) -> None:
        """Check that ``source`` parses as TypeScript.

        Raises:
            ParseError: naming ``path`` and the line and column of the problem.
            BackendError: if the ``typescript`` extra isn't installed.
        """
        _parse(source, path)

    def describe(self, op: Operation) -> str | None:
        """An import as TypeScript, e.g. ``import { users } from "./users"``."""
        return _statement(_wanted(op), op.module_name, '"') if isinstance(op, AddImport) else None

    def apply(self, source: str, op: Operation) -> str:
        """Return ``source`` with ``op`` applied.

        Raises:
            ParseError: if ``source`` isn't valid TypeScript.
            PlanError: if a name in ``op`` can't be one in TypeScript.
            ConflictError: if the file already imports something else by the same name.
            UnsupportedOperationError: if this backend doesn't support ``op``.
        """
        if not isinstance(op, AddImport):
            raise UnsupportedOperationError(
                f"the typescript backend has no handler for {type(op).__name__}"
            )
        bom = "\ufeff" if source.startswith("\ufeff") else ""
        tree = _parse(source, op.path)
        return bom + tree.spliced(_add_import(tree, op))


def _parse(source: str, path: str) -> Tree:
    try:
        import tree_sitter
        import tree_sitter_typescript
    except ImportError as exc:
        raise BackendError(
            f"Editing {path} needs tree-sitter and its TypeScript grammar, which aren't installed.",
            hint=_EXTRA_HINT,
        ) from exc
    # In .tsx files, <T>x is an element; in the others it's a cast.
    grammar: Any = (
        tree_sitter_typescript.language_tsx()
        if path.endswith(".tsx")
        else tree_sitter_typescript.language_typescript()
    )
    text = source.removeprefix("\ufeff").encode()
    tree = Tree(text, tree_sitter.Parser(tree_sitter.Language(grammar)).parse(text).root_node)
    problem = tree.problem()
    if problem is not None:
        line, column = problem
        raise ParseError(
            f"{path!r} isn't valid TypeScript, or uses syntax that joinwright's TypeScript"
            f" parser (tree-sitter) doesn't support yet: line {line}, column {column}",
            hint=f"Fix the syntax error in {path} and run again. If tsc accepts the file, make"
            " the change by hand.",
        )
    return tree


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
class _Name:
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


def _wanted(op: AddImport) -> list[_Name]:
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
        return [_Name(alias, module, _ALL)]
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
        names.append(_Name(alias or exported, module, exported, type_only=exported != name))
    return _once_each(where, names)


def _once_each(where: str, names: list[_Name]) -> list[_Name]:
    """``names`` with each local name once: ``T`` and ``type T`` are just ``T``."""
    by_local: dict[str, _Name] = {}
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
class _Import:
    """An import statement at the top level of the file."""

    node: "Node"
    module: str
    names: tuple[_Name, ...]
    clause: "Node | None"  # what's imported: None if it only runs the module
    braces: "Node | None"  # the { ... } in the clause
    type_only: bool  # import type ...
    plain: bool  # not import x = require(...), and without attributes (with { ... })

    @property
    def has_default(self) -> bool:
        return self.clause is not None and self.clause.children[0].type == "identifier"

    @property
    def only_default(self) -> bool:
        return self.has_default and self.clause is not None and self.clause.child_count == 1


def _child(node: "Node", kind: str) -> "Node | None":
    return next((child for child in node.children if child.type == kind), None)


def _imports(tree: Tree) -> list[_Import]:
    return [_import(tree, node) for node in tree.root.children if node.type == "import_statement"]


def _import(tree: Tree, node: "Node") -> _Import:
    type_only = _child(node, "type") is not None
    require = _child(node, "import_require_clause")
    if require is not None:
        local, string = _child(require, "identifier"), _child(require, "string")
        assert local is not None and string is not None
        # Not the same thing as any import AddImport makes, so its "name" matches none.
        bound = _Name(tree.text(local), _unquoted(tree, string), "require()", type_only)
        return _Import(node, bound.module, (bound,), None, None, type_only, plain=False)
    source = _child(node, "string")
    assert source is not None  # the only other form of the statement ends in one
    module = _unquoted(tree, source)
    clause = _child(node, "import_clause")
    names: list[_Name] = []
    braces = None
    for child in clause.children if clause is not None else ():
        if child.type == "identifier":
            names.append(_Name(tree.text(child), module, "default", type_only))
        elif child.type == "namespace_import":
            local = _child(child, "identifier")
            assert local is not None
            names.append(_Name(tree.text(local), module, _ALL, type_only))
        elif child.type == "named_imports":
            braces = child
            names += [_specifier(tree, item, module, type_only) for item in _specifiers(child)]
    plain = _child(node, "import_attribute") is None
    return _Import(node, module, tuple(names), clause, braces, type_only, plain)


def _specifiers(braces: "Node") -> list["Node"]:
    return [child for child in braces.children if child.type == "import_specifier"]


def _specifier(tree: Tree, node: "Node", module: str, type_only: bool) -> _Name:
    name = node.child_by_field_name("name")
    assert name is not None
    alias = node.child_by_field_name("alias") or name
    typed = type_only or node.children[0].type == "type"
    exported = _unquoted(tree, name) if name.type == "string" else tree.text(name)
    return _Name(tree.text(alias), module, exported, typed)


def _unquoted(tree: Tree, string: "Node") -> str:
    return tree.text(string)[1:-1]


def _add_import(tree: Tree, op: AddImport) -> list[Splice]:
    """The edits that make the import ``op`` describes; none if it's already there."""
    wanted = _wanted(op)
    imports = _imports(tree)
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
        codes = [_Name(name.local, name.module, name.name).code() for name in types]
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


def _is_there(op: AddImport, wanted: _Name, found: _Name | None) -> bool:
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


_VALUE, _TYPE_ONLY, _NAMESPACE = "value", "type", "namespace"
# What a declaration's name means. An import can't share a meaning with it (TS2440).
_MEANINGS = {
    "variable_declarator": ("variable", {_VALUE}),
    "function_declaration": ("function", {_VALUE}),
    "generator_function_declaration": ("function", {_VALUE}),
    "function_signature": ("function", {_VALUE}),
    "class_declaration": ("class", {_VALUE, _TYPE_ONLY}),
    "abstract_class_declaration": ("class", {_VALUE, _TYPE_ONLY}),
    "enum_declaration": ("enum", {_VALUE, _TYPE_ONLY}),
    "interface_declaration": ("interface", {_TYPE_ONLY}),
    "type_alias_declaration": ("type", {_TYPE_ONLY}),
    "import_alias": ("import", {_VALUE, _TYPE_ONLY}),  # import x = Some.Thing
    "internal_module": ("namespace", {_VALUE, _NAMESPACE}),
    "module": ("namespace", {_VALUE, _NAMESPACE}),
}
# What an exported one can't share either: TypeScript would merge it with the import, and
# rejects that because the import isn't exported (TS2395).
_EXPORTED_MEANINGS = {
    "variable": {_TYPE_ONLY},
    "interface": {_NAMESPACE},
    "type": {_NAMESPACE},
    "namespace": {_TYPE_ONLY},
}
# Statements that only wrap a declaration.
_WRAPPERS = ("export_statement", "ambient_declaration", "expression_statement")


def _check_declared(tree: Tree, op: AddImport, names: Sequence[_Name]) -> None:
    """Check the file doesn't declare any of ``names`` itself.

    Raises:
        ConflictError: if it does, with the same meaning.
    """
    if not names:
        return
    for node, exported in _declarations(tree.root):
        what, meanings = _MEANINGS[node.type]
        if what == "namespace" and not _has_values(node):
            meanings = {_NAMESPACE}
        elif exported:
            meanings = meanings | _EXPORTED_MEANINGS.get(what, set())
        article = "an" if what[0] in "aeiou" else "a"
        for local in _declared_names(tree, node):
            for name in names:
                wanted = {_TYPE_ONLY} if name.type_only else {_VALUE}
                if name.name == _ALL:
                    wanted.add(_NAMESPACE)
                if name.local == local and wanted & meanings:
                    raise ConflictError(
                        f"AddImport {op.path!r}: the file already has {article} {what} named"
                        f" {local!r},"
                        f" on line {node.start_point[0] + 1}",
                        hint=f"Rename it in {op.path} and run again, or import the new one with"
                        " an alias.",
                    )


def _declarations(parent: "Node", exported: bool = False) -> "Iterator[tuple[Node, bool]]":
    """The declarations directly in ``parent``, and whether each is exported."""
    for node in parent.named_children:
        if node.type in _MEANINGS:
            yield node, exported
        elif node.type in ("lexical_declaration", "variable_declaration", *_WRAPPERS):
            yield from _declarations(node, exported or node.type == "export_statement")


def _has_values(namespace: "Node") -> bool:
    """Whether a namespace has anything but types in it, so that it exists at run time."""
    body = namespace.child_by_field_name("body")
    return body is not None and any(
        _VALUE in _MEANINGS[node.type][1] for node, _ in _declarations(body)
    )


def _declared_names(tree: Tree, node: "Node") -> "Iterator[str]":
    """The names a declaration binds: several, if it takes a value apart."""
    stack = [node.child_by_field_name("name") or node.named_children[0]]
    while stack:
        part = stack.pop()
        if part.type in ("identifier", "type_identifier", "shorthand_property_identifier_pattern"):
            yield tree.text(part)
        elif part.type in ("assignment_pattern", "object_assignment_pattern", "nested_identifier"):
            stack.append(part.named_children[0])  # x = 1, or a.b: only the first part is a name
        elif part.type == "pair_pattern":
            stack.append(part.named_children[-1])  # key: x
        elif part.type in ("object_pattern", "array_pattern", "rest_pattern"):
            stack.extend(part.named_children)


def _append_names(tree: Tree, braces: "Node", codes: Sequence[str]) -> list[Splice]:
    return append_items(tree, braces, _specifiers(braces), codes)


def _statement(names: Sequence[_Name], module: str, quote: str) -> str:
    """An import statement, without a semicolon."""
    source = f"{quote}{module}{quote}"
    if not names:
        return f"import {source}"
    if names[0].name == _ALL:
        return f"import * as {names[0].local} from {source}"
    if all(name.type_only for name in names):
        codes = [_Name(name.local, module, name.name).code() for name in names]
        return f"import type {{ {', '.join(codes)} }} from {source}"
    default = next((name for name in names if name.is_default), None)
    parts = [] if default is None else [default.local]
    codes = [name.code() for name in names if name is not default]
    if codes:
        parts.append(f"{{ {', '.join(codes)} }}")
    return f"import {', '.join(parts)} from {source}"


# --- a new import statement ------------------------------------------------------------

_DIRECTIVE = "expression_statement"
# Comments TypeScript and its tools only read at the top of the file, before any import.
# A tag counts at the start of a line of the comment, not where the text mentions it.
_PINNED = re.compile(
    r"\A///|^[ \t]*(?://|/?\*+)?[ \t]*@(?:ts-(?:no)?check|jsx|jest-|vitest-)", re.M
)
# Statements that need no semicolon, so they don't show whether the file uses them.
_NO_SEMICOLON = (
    "comment",
    "hash_bang_line",
    "function_declaration",
    "generator_function_declaration",
    "function_expression",  # export default function () {}
    "generator_function",
    "class",
    "class_declaration",
    "abstract_class_declaration",
    "enum_declaration",
    "interface_declaration",
    "internal_module",
    "module",
    "statement_block",
    "if_statement",
    "for_statement",
    "for_in_statement",
    "while_statement",
    "do_statement",
    "try_statement",
    "switch_statement",
    "labeled_statement",
    "empty_statement",
)


def _new_statement(
    tree: Tree, imports: Sequence[_Import], names: Sequence[_Name], module: str
) -> Splice:
    """Add an import after the imports at the top of the file."""
    top = _top(tree)
    last_import = next((n for n in reversed(top) if n.type == "import_statement"), None)
    code = _statement(names, module, _quote(tree, imports)) + _semicolon(tree, last_import)
    children = tree.root.children
    rest = [n for n in children if n.type not in ("comment", "hash_bang_line") and n not in top]
    if top:
        last = last_import or top[-1]
        end = _end_with_comment(children, last)
        if last_import is not None:
            return Splice(end, end, f"\n{code}")
        # Only directives ("use client"): set the import off with blank lines.
        gap = "" if tree.source[end:].startswith(b"\n\n") or not rest else "\n"
        return Splice(end, end, f"\n\n{code}{gap}")
    if not rest:
        text = tree.source.decode().rstrip()
        return Splice(len(text.encode()), len(tree.source), f"{text and '\n\n'}{code}\n")
    start = _code_start(tree, children, rest[0])
    return Splice(start, start, f"{code}\n\n")


def _top(tree: Tree) -> list["Node"]:
    """The directives and imports the file starts with."""
    top: list[Node] = []
    for node in tree.root.children:
        if node.type in ("comment", "hash_bang_line"):
            continue
        is_directive = (
            node.type == _DIRECTIVE
            and node.children[0].type == "string"
            and not any(n.type == "import_statement" for n in top)
        )
        if node.type != "import_statement" and not is_directive:
            break
        top.append(node)
    return top


def _end_with_comment(children: Sequence["Node"], node: "Node") -> int:
    """The end of ``node``, or of the comment after it on its line."""
    after = children[children.index(node) + 1 :]
    if after and after[0].type == "comment" and after[0].start_point[0] == node.end_point[0]:
        return after[0].end_byte
    return node.end_byte


def _code_start(tree: Tree, children: Sequence["Node"], first: "Node") -> int:
    """Where the file's code starts: ``first``, with the comments directly above it.

    Comments set off by a blank line are the file's header, and stay above the import, like
    those that only work at the top.
    """
    start = first
    for node in reversed(children[: children.index(first)]):
        attached = start.start_point[0] - node.end_point[0] <= 1
        if node.type != "comment" or not attached or _PINNED.search(tree.text(node)):
            break
        start = node
    return start.start_byte


def _quote(tree: Tree, imports: Sequence[_Import]) -> str:
    """The quote character of the last import, or else of the file's first string."""
    if imports:
        string = _child(imports[-1].node, "string")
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


def _semicolon(tree: Tree, last_import: "Node | None") -> str:
    """``";"``, unless the file leaves them out."""
    nodes = [last_import] if last_import is not None else tree.root.children
    ends = [tree.text(node).endswith(";") for node in nodes if _shows_semicolons(node)]
    return ";" if any(ends) or not ends else ""


def _shows_semicolons(node: "Node") -> bool:
    """Whether a file that uses semicolons would end ``node`` with one."""
    while node.type in _WRAPPERS and node.named_children:
        inner = node.named_children[-1]
        if inner.type in _NO_SEMICOLON:
            return False
        if inner.type not in _WRAPPERS:
            return True
        node = inner
    return node.type not in _NO_SEMICOLON
