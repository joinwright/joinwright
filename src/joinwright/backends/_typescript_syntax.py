"""TypeScript as tree-sitter reads it: parsing, declarations, and comparing by meaning."""

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from joinwright.backends._tree_sitter import Tree
from joinwright.errors import BackendError, ParseError

if TYPE_CHECKING:
    from tree_sitter import Node

__all__ = [
    "NAMESPACE",
    "NO_SEMICOLON",
    "TYPE",
    "VALUE",
    "Declared",
    "Part",
    "bound_names",
    "comments",
    "comments_between",
    "declarations",
    "end_of_line",
    "find_child",
    "is_binding",
    "parse",
    "parts",
    "read",
    "shape",
    "shows_semicolons",
    "start_with_comments",
]

_EXTRA_HINT = (
    "Install the typescript extra: pip install 'joinwright[typescript]'"
    " (or uv add 'joinwright[typescript]')."
)


def read(source: str, path: str) -> Tree:
    """Parse ``source``, which may have syntax errors, by the grammar for ``path``.

    Raises:
        BackendError: if the ``typescript`` extra isn't installed.
    """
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
    return Tree(text, tree_sitter.Parser(tree_sitter.Language(grammar)).parse(text).root_node)


def parse(source: str, path: str) -> Tree:
    """Parse ``source``, the text of ``path``.

    Raises:
        ParseError: naming ``path`` and the line and column of the problem.
        BackendError: if the ``typescript`` extra isn't installed.
    """
    tree = read(source, path)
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


def find_child(node: "Node", kind: str) -> "Node | None":
    """The first child of ``node`` of type ``kind``."""
    return next((child for child in node.children if child.type == kind), None)


# --- declarations ----------------------------------------------------------------------

VALUE, TYPE, NAMESPACE = "value", "type", "namespace"
# What a declaration's name means. Two things in a scope can't share a name and a meaning.
_MEANINGS = {
    "variable_declarator": ("variable", {VALUE}),
    "function_declaration": ("function", {VALUE}),
    "generator_function_declaration": ("function", {VALUE}),
    "function_signature": ("function", {VALUE}),
    "class_declaration": ("class", {VALUE, TYPE}),
    "abstract_class_declaration": ("class", {VALUE, TYPE}),
    "enum_declaration": ("enum", {VALUE, TYPE}),
    "interface_declaration": ("interface", {TYPE}),
    "type_alias_declaration": ("type", {TYPE}),
    "import_alias": ("import", {VALUE, TYPE}),  # import x = Some.Thing
    "internal_module": ("namespace", {VALUE, NAMESPACE}),
    "module": ("namespace", {VALUE, NAMESPACE}),
}
# What an exported one can't share with an import either: TypeScript would merge the two, and
# rejects that because the import isn't exported (TS2395; TS2652 for a default export).
_EXPORTED_MEANINGS = {
    "variable": {TYPE},
    "interface": {NAMESPACE},
    "type": {NAMESPACE},
    "namespace": {TYPE},
}
# Statements that only wrap a declaration.
_WRAPPERS = ("export_statement", "ambient_declaration", "expression_statement")


@dataclass(frozen=True)
class Declared:
    """A name a statement declares."""

    node: "Node"
    name: str
    what: str  # "class", "function", "variable", "interface", ...
    meanings: frozenset[str]
    taken_from_imports: frozenset[str]
    """The meanings that an import of the same name can't have (TS2440, TS2395)."""


def declarations(tree: Tree, statements: "Iterable[Node]") -> Iterator[Declared]:
    """What ``statements`` declare, several names if they take a value apart."""
    for node, exported in _declarations(statements):
        what, meanings = _MEANINGS[node.type]
        taken = meanings
        if what == "namespace" and not _has_values(node):
            meanings = taken = {NAMESPACE}
        elif exported:
            taken = meanings | _EXPORTED_MEANINGS.get(what, set())
        for name in bound_names(tree, node.child_by_field_name("name") or node.named_children[0]):
            yield Declared(node, name, what, frozenset(meanings), frozenset(taken))


def _declarations(
    statements: "Iterable[Node]", exported: bool = False
) -> "Iterator[tuple[Node, bool]]":
    """The declarations among ``statements``, and whether each is exported."""
    for node in statements:
        if node.type in _MEANINGS and node.is_named:
            yield node, exported
        elif node.type in ("lexical_declaration", "variable_declaration", *_WRAPPERS):
            yield from _declarations(
                node.named_children, exported or node.type == "export_statement"
            )


def is_binding(node: "Node") -> bool:
    """Whether ``node``, a name, is where a declaration or parameter gives something that name."""
    parent = node.parent
    assert parent is not None  # only the root has none
    if parent.type in ("required_parameter", "optional_parameter"):
        name = parent.child_by_field_name("pattern")
    elif parent.type in _MEANINGS:
        name = parent.child_by_field_name("name")
    else:
        return False
    return name is not None and name.id == node.id


def _has_values(namespace: "Node") -> bool:
    """Whether a namespace has anything but types in it, so that it exists at run time."""
    body = namespace.child_by_field_name("body")
    return body is not None and any(
        VALUE in _MEANINGS[node.type][1] for node, _ in _declarations(body.named_children)
    )


def bound_names(tree: Tree, pattern: "Node") -> "Iterator[str]":
    """The names ``pattern`` binds: ``a`` and ``b`` in ``{ a, c: [b] }``."""
    stack = [pattern]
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


# --- layout ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Part:
    """A statement, class member, decorator or comment in a body, and where it's written.

    That differs from where the parser puts its node. In code without semicolons, the parser
    ends a statement with the comment after it, and with a ``;`` that starts a later line::

        a = 1 // about a
        ;[b].map(f)

    Here the comment is a part of its own, and the ``;`` belongs to what comes after it.
    """

    node: "Node"
    start: int
    end: int


def parts(tree: Tree, body: "Node") -> list[Part]:
    """What's directly in ``body``, in order, without its braces."""
    found: list[Part] = []
    lead: int | None = None  # a ; that starts the line of the next statement
    children = body.children
    if body.type != "program":  # a comment can come after the brace too: see _ending
        close = next(i for i in reversed(range(len(children))) if children[i].type == "}")
        children = children[1:close]
    # Where the code after each child starts.
    starts: list[int | None] = []
    following: int | None = None
    for node in reversed(children):
        starts.append(following)
        if node.type not in _TRIVIA:
            following = node.start_byte
    for node, after in zip(children, reversed(starts), strict=True):
        if node.type in _TRIVIA:
            found.append(Part(node, node.start_byte, node.end_byte))
            continue
        if node.type in (";", "empty_statement"):
            last = next((i for i in reversed(range(len(found))) if not _is_trivia(found[i])), None)
            if after is not None and _leads(
                tree, found[last].end if last is not None else 0, node, after
            ):
                lead = node.start_byte
            elif last is not None:
                found[last] = replace(found[last], end=node.end_byte)
            continue
        end, semicolon, after_it = _ending(node)
        start, lead = node.start_byte if lead is None else lead, None
        if semicolon is not None:
            if after is not None and _leads(tree, end, semicolon, after):
                lead = semicolon.start_byte
            else:
                end, after_it = semicolon.end_byte, []
        found.append(Part(node, start, end))
        found += [Part(comment, comment.start_byte, comment.end_byte) for comment in after_it]
    return found


_TRIVIA = ("comment", "hash_bang_line")


def _is_trivia(part: Part) -> bool:
    return part.node.type in _TRIVIA


def _leads(tree: Tree, end: int, semicolon: "Node", after: int) -> bool:
    """Whether ``semicolon`` starts a line for what's ``after`` it, below code that ends at
    ``end``."""
    start = semicolon.start_byte
    return (
        tree.starts_line(start)
        and tree.same_line(start, after)
        and (end == 0 or not tree.same_line(end, start))
    )


def _ending(node: "Node") -> "tuple[int, Node | None, list[Node]]":
    """Where the code of ``node`` ends, its semicolon, and the comments between or after."""
    semicolon: Node | None = None
    comments: list[Node] = []
    stack = [node]
    while True:
        part = stack.pop()
        if part.children:
            stack.extend(part.children)
        elif part.type == "comment":
            comments.insert(0, part)
        elif part.type == ";" and semicolon is None and not _is_empty(part.parent):
            semicolon = part
        else:
            return part.end_byte, semicolon, comments


def _is_empty(node: "Node | None") -> bool:
    return node is not None and node.type == "empty_statement"  # if (a);


def end_of_line(tree: Tree, among: Sequence[Part], part: Part) -> int:
    """The end of ``part``, or of the comments after it on its line."""
    end = part.end
    for other in among[among.index(part) + 1 :]:
        if other.node.type != "comment" or not tree.same_line(end, other.start):
            break
        end = other.end
    return end


# Comments TypeScript and its tools only read at the top of the file, before any import.
# A tag counts at the start of a line of the comment, not where the text mentions it.
_PINNED = re.compile(
    r"\A///|^[ \t]*(?://|/?\*+)?[ \t]*@(?:ts-(?:no)?check|jsx|jest-|vitest-)", re.M
)


def start_with_comments(
    tree: Tree, among: Sequence[Part], part: Part, *, below: int | None = None, top: bool = True
) -> int:
    """Where ``part`` starts, with the comments directly above it.

    Not with a comment on the line of what ends at ``below``, which is about that. Nor, at the
    ``top`` level, with one that only works at the top of the file.
    """
    start = part.start
    for other in reversed(among[: among.index(part)]):
        if (
            other.node.type != "comment"
            or tree.source.count(b"\n", other.end, start) > 1
            or (
                below is not None
                and tree.same_line(below, other.start)
                and not tree.same_line(below, start)
            )
            or (top and _PINNED.search(tree.text(other.node)))
        ):
            break
        start = other.start
    return start


# --- semicolons ------------------------------------------------------------------------

# Statements that need no semicolon, so they don't show whether the file uses them.
NO_SEMICOLON = (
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


def shows_semicolons(node: "Node") -> bool:
    """Whether a file that uses semicolons would end ``node`` with one."""
    while node.type in _WRAPPERS:
        inner = next(c for c in reversed(node.named_children) if c.type != "comment")
        if inner.type in NO_SEMICOLON:
            return False
        if inner.type not in _WRAPPERS:
            return True
        node = inner
    return node.type not in NO_SEMICOLON


# --- comparing code by meaning ---------------------------------------------------------

_IDENTIFIER = re.compile(r"[^\W\d][\w$]*|\$[\w$]*")
_CHAINS = ("member_expression", "call_expression", "subscript_expression")
_GROUPS = (
    "parenthesized_expression",
    "parenthesized_type",
    "union_type",  # one with a single type: the leading | of a longer one
    "intersection_type",
)
_BODIES = ("program", "statement_block", "class_body")
# x => y, as if it were (x) => y
_ONE_PARAMETER = (
    [("(", "formal_parameters"), ("leaf", "("), ("(", "required_parameter")],
    [(")", ""), ("leaf", ")"), (")", "")],
)

# new A, as if it were new A()
_NO_ARGUMENTS = [("(", "arguments"), ("leaf", "("), ("leaf", ")"), (")", "")]
# Where quotes around a name make no difference.
_KEYS = {
    "pair": "key",
    "pair_pattern": "key",
    "property_signature": "name",
    "method_signature": "name",
    "abstract_method_signature": "name",
    "method_definition": "name",
    "public_field_definition": "name",
    "enum_assignment": "name",
    "enum_body": "name",
}


def shape(tree: Tree, node: "Node") -> list[tuple[str, str]]:
    """``node`` without what a formatter may change, to compare code by meaning.

    Left out: comments, layout, semicolons, trailing commas, the kind of quotes, quotes
    around keys, how a number is written, and parentheses that only group. It's flat, since
    code can be nested deeper than Python can recurse.
    """
    result: list[tuple[str, str]] = []
    stack: list[Node | tuple[str, str]] = [node]
    while stack:
        part = stack.pop()
        if isinstance(part, tuple):
            result.append(part)
            continue
        part = _ungrouped(tree, part)
        if part.type == "string" and part.is_named:
            result.append(("string", _string(tree, part)))
        elif part.type == "jsx_text":
            result.append(("jsx_text", _jsx_text(tree.text(part))))
        elif part.type == "number":
            result.append(("leaf", _number(tree.text(part))))
        elif not part.children:
            result.append(("leaf", tree.text(part)))
        else:
            result.append(("(", part.type))
            stack.append((")", ""))
            if part.type == "new_expression" and part.child_by_field_name("arguments") is None:
                stack += reversed(_NO_ARGUMENTS)
            for inner in reversed(_meaningful(part)):
                if part.type == "arrow_function" and inner == part.child_by_field_name("parameter"):
                    before, after = _ONE_PARAMETER
                    stack += [*reversed(after), inner, *reversed(before)]
                elif (
                    inner.type == "string"
                    and _is_key(part, inner)
                    and _IDENTIFIER.fullmatch(name := tree.text(inner)[1:-1])
                ):
                    stack.append(("leaf", name))  # { "a": 1 } is { a: 1 }
                else:
                    stack.append(inner)
    return result


def _ungrouped(tree: Tree, node: "Node") -> "Node":
    """``node`` without parentheses that change nothing, since the tree has the grouping."""
    while node.type in _GROUPS:
        named = [child for child in node.named_children if child.type != "comment"]
        parent = node.parent
        if len(named) != 1 or parent is None:
            break
        inner = named[0]
        if parent.type in _CHAINS and "?." in tree.text(inner):
            break  # (a?.b).c fails if a is missing, and a?.b.c doesn't
        if parent.type == "expression_statement" and inner.type == "string":
            break  # "use strict" is a directive, and ("use strict") isn't
        node = inner
    return node


def _meaningful(node: "Node") -> list["Node"]:
    """The children of ``node`` that say something."""
    children = [child for child in node.children if child.type != "comment"]
    kept = []
    for index, part in enumerate(children):
        following = children[index + 1] if index + 1 < len(children) else None
        if part.type == ";":
            continue
        if part.type == "empty_statement" and node.type in _BODIES:
            continue
        if part.type == "," and (
            node.type in ("object_type", "interface_body")  # { a: 1, b: 2 } or { a: 1; b: 2 }
            or (
                following is not None
                and following.type in (")", "]", "}", ">")
                and children[index - 1].is_named  # [1,,] has two items, and [1,] one
            )
        ):
            continue
        if part.type in ("|", "&") and node.type in ("union_type", "intersection_type"):
            continue  # one may come first
        kept.append(part)
    return kept


def _is_key(parent: "Node", node: "Node") -> bool:
    field = _KEYS.get(parent.type)
    return field is not None and node in parent.children_by_field_name(field)


def _number(text: str) -> str:
    """``text`` as Prettier writes it: ``0xff`` for ``0XFF``, and ``0.5`` for ``.50``."""
    text = text.lower()
    if text.startswith(("0x", "0b", "0o")):
        return text
    text = re.sub(r"^\.", "0.", text.replace("e+", "e"))
    text = re.sub(r"(\.\d*?)0+(?=e|$)", r"\1", text)
    return re.sub(r"\.(?=e|$)", "", text)


def _string(tree: Tree, string: "Node") -> str:
    """The contents of ``string``, as they'd be without having to escape its quotes."""
    parts = [tree.text(part) for part in string.children[1:-1]]
    return "".join(part[1] if part in ("\\'", '\\"') else part for part in parts)


def _jsx_text(text: str) -> str:
    """``text`` as JSX renders it: without line breaks and the spaces around them."""
    first, *rest = text.split("\n")
    if not rest:
        return text
    lines = [first.rstrip(), *[line.strip() for line in rest[:-1]], rest[-1].lstrip()]
    return " ".join(line for line in lines if line)


def comments(tree: Tree) -> list[str]:
    """The comments of a file, whatever their indentation."""
    found = []
    stack = [tree.root]
    while stack:
        node = stack.pop()
        if node.type == "comment":
            found.append("\n".join(line.strip() for line in tree.text(node).split("\n")))
        stack.extend(reversed(node.children))
    return found


def comments_between(root: "Node", start: int, end: int) -> "list[Node]":
    """The comments in ``root`` that start from the byte ``start`` on and before ``end``."""
    found = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "comment" and start <= node.start_byte < end:
            found.append(node)
        stack += [n for n in reversed(node.children) if n.end_byte > start and n.start_byte < end]
    return found
