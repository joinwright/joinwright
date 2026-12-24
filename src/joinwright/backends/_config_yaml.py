"""The YAML edit backend: config ops on ``.yaml`` and ``.yml`` files (ADR-0020).

It needs ruamel.yaml, from the ``yaml`` extra: ``pip install 'joinwright[yaml]'``. Without
it, editing a YAML file is a :class:`~joinwright.errors.BackendError` saying so, before
anything is changed; nothing else needs it.

ruamel.yaml keeps comments, key order and quotes, but writes a whole file with one
indentation, which isn't always the file's own. So the edit isn't written as ruamel.yaml
writes the file: the file is written by ruamel.yaml twice, before and after the edit, and
only the lines that differ are carried over into the file as it was. Each of those lines
is placed next to lines that ruamel.yaml writes as they are in the file, and before
comments that head the next key (``# Deploy``), which ruamel.yaml attaches to the item
before them. Each indentation
the file uses is tried in turn; if the lines can't be placed with any of them, the edit is
a :class:`~joinwright.errors.ConflictError`, because writing the file as ruamel.yaml
writes it would change lines the edit didn't touch (ADR-0012).

An edit that would change a value anchored (``&name``) and used elsewhere, or a value
merged in with ``<<``, is a conflict too: YAML would change it everywhere it's used.
Custom tags (``!Ref``) are kept, and are part of the data the edit is checked against.

New mappings and sequences are written in block style, or in flow style
(``{a: 1}``, ``[a, b]``) inside one written in flow style. A string appended next to
quoted strings, or replacing one, gets the same quotes.
"""

import difflib
import io
import itertools
import re
from collections.abc import Iterator, Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from typing import Any

from joinwright._plan import Operation
from joinwright.backends._config import (
    FENCE,
    Chain,
    ConfigBackend,
    ConfigOp,
    end_of_value,
    is_trivia,
    last_index,
    same_value,
    show,
)
from joinwright.backends._cutting import cut_lines, split_lines
from joinwright.errors import BackendError, ConflictError, ParseError
from joinwright.ops._config import AddDependency, AppendToArray, ConfigValue, SetKey, format_key

__all__ = ["YamlBackend"]

_EXTRA_HINT = (
    "Install the yaml extra: pip install 'joinwright[yaml]' (or uv add 'joinwright[yaml]')."
)


def _ruamel(path: str) -> Any:
    """The ``ruamel.yaml`` module, or a clear error if the ``yaml`` extra isn't installed."""
    try:
        import ruamel.yaml
    except ImportError as exc:
        raise BackendError(
            f"Editing {path} needs ruamel.yaml, which isn't installed.", hint=_EXTRA_HINT
        ) from exc
    return ruamel.yaml


class _Documents(list[Any]):
    """A file with more than one YAML document, which joinwright doesn't edit."""


class _Unplaceable(Exception):
    """The edit's lines can't be carried into the file without changing others."""


@dataclass(frozen=True)
class _Tagged:
    """A scalar with a custom tag, such as ``!Ref name``, as plain data."""

    tag: str
    value: object


class YamlBackend(ConfigBackend):
    """Applies :class:`~joinwright.ops.SetKey` and :class:`~joinwright.ops.AppendToArray`
    to YAML files."""

    name = "yaml"
    extensions = (".yaml", ".yml")
    table = "mapping"
    array = "sequence"

    _document: Any = None
    """The document being edited, for :meth:`check_shared`."""

    def load(self, source: str, path: str) -> Any:
        """Parse ``source`` keeping its layout; an empty file is an empty mapping."""
        documents = list(self._yaml(source, path).load_all(source))
        if len(documents) > 1:
            return _Documents(documents)
        if not documents or documents[0] is None:
            return _ruamel(path).CommentedMap()
        _keep_anchors(documents[0])
        return documents[0]

    def cut(self, source: str, op: SetKey | AppendToArray) -> str:
        """Cut its lines out of the file, or if it has none of its own, let ruamel.yaml do it.

        Raises:
            BackendError: if ruamel.yaml would change other lines.
        """
        document = self.load(source, op.path)
        parents = [document]
        for key in op.keys[:-1]:
            parents.append(parents[-1][key])
        parent, item = parents[-1], op.keys[-1]
        keys: list[Any] = [*op.keys[:-1], item]
        if isinstance(op, AppendToArray):
            parents.append(parent := parent[item])
            keys.append(last_index(parent, op.value))
        elif item not in parent._ok:
            raise ConflictError("it's merged in with <<")
        text = _cut_block(source, parents, keys)
        if text is not None:
            return text
        del parent[keys[-1]]
        try:
            return self.dump(document, source)
        except _Unplaceable:
            raise BackendError("the lines around it would change") from None

    def apply(self, source: str, op: Operation) -> str:
        """Return ``source`` with the config op ``op`` applied; see the module docstring.

        Raises:
            ConflictError: as for every config backend; and if the edit's lines can't be
                written without changing lines it doesn't touch.
        """
        try:
            return super().apply(source, op)
        except _Unplaceable:
            assert isinstance(op, SetKey | AppendToArray)
            if isinstance(op, SetKey):
                change = f"set {format_key(op.keys)}"
            else:
                change = f"add {show(op.value)} to {format_key(op.keys)}"
            raise ConflictError(
                f"{type(op).__name__} {op.path!r}: joinwright can't {change} without"
                " re-indenting lines it didn't change (ruamel.yaml writes the lines around"
                " it differently, e.g. because the file indents its lists in more than one"
                " way)",
                hint=f"Make the change to {op.path} by hand, or indent its lists one way.",
            ) from None

    def root(self, document: Any, op: ConfigOp) -> MutableMapping[str, Any]:
        """The top-level mapping.

        Raises:
            ConflictError: if the file has more than one document, or isn't a mapping.
        """
        if isinstance(document, _Documents):
            raise ConflictError(
                f"{type(op).__name__} {op.path!r}: the file has {len(document)} YAML"
                f" documents, and joinwright only edits files with one, so"
                f" {format_key(op.keys)} can't be changed",
                hint=f"Make the change to {op.path} by hand.",
            )
        self._document = document
        return super().root(document, op)

    def dump(self, document: Any, source: str) -> str:
        """Carry the lines the edit changed into ``source``; see the module docstring.

        Each indentation ``source`` uses is tried, the first one found first: a file that
        indents sequences in more than one way may need another for the part edited.

        Raises:
            _Unplaceable: if no indentation lets the lines be carried over.
        """
        original = self.load(source, "")
        if not original and not _flow(original):  # no data, so no lines but comments to keep
            comments = [line for line in source.splitlines(keepends=True) if line[:1] == "#"]
            return "".join(comments) + _dumps(self._yaml(source, ""), document)
        for indentation in _indentations(source):
            yaml = self._yaml(source, "", indentation)
            edited = _dumps(yaml, document)
            baseline = _dumps(yaml, original)
            for headings in (True, False):
                text = _transplant(source, baseline, edited, headings=headings)
                if text is not None and self._same_data(text, edited):
                    return text
        raise _Unplaceable

    def fence(self, source: str, op: SetKey) -> str | None:
        """A key beside the one replaced, unless they're in a flow mapping (``{a: 1}``)."""
        parent = self.load(source, op.path)
        for key in op.keys[:-1]:
            parent = parent.get(key) if isinstance(parent, Mapping) else None
        key = op.keys[-1]
        if (
            not isinstance(parent, Mapping)
            or key not in getattr(parent, "_ok", ())
            or _flow(parent)
        ):
            return None
        start, column = parent.lc.key(key)  # type: ignore[attr-defined]
        lines = source.splitlines(keepends=True)
        below = next(
            (i for i in range(start + 1, len(lines)) if _is_below(lines[i], column)), len(lines)
        )
        # Comments between the key and its value stay with the key.
        first = next((i for i in range(start + 1, below) if not is_trivia(lines[i])), start)
        # What looks like a comment can be the end of a block scalar (|). Then a line above it
        # would change the data.
        for position in range(end_of_value(lines, first, below), below):
            fence = f"{' ' * column}{FENCE}: 0\n"
            text = "".join([*lines[:position], fence, *lines[position:]])
            if self._is_fenced(text, source, op):
                return text
        return None

    def _is_fenced(self, text: str, source: str, op: SetKey) -> bool:
        try:
            data: Any = self.data(text)
        except _ruamel("").YAMLError:
            return False
        parent = data
        for key in op.keys[:-1]:
            parent = parent[key]
        return parent.pop(FENCE, None) == 0 and same_value(data, self.data(source))

    def _same_data(self, text: str, edited: str) -> bool:
        """Whether ``text``, lines carried into the file, parses to the data of ``edited``."""
        try:
            data = self.data(text)
        except _ruamel("").YAMLError:  # lines placed in the wrong block
            return False
        return same_value(data, self.data(edited))

    def validate(self, source: str, path: str) -> None:
        """Check ``source`` is valid YAML.

        Raises:
            BackendError: if ruamel.yaml isn't installed.
            ParseError: naming ``path``, the line and the column.
        """
        ruamel = _ruamel(path)
        try:
            for _document in ruamel.YAML(typ="rt").load_all(source):
                pass
        except ruamel.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            where = f"line {mark.line + 1}, column {mark.column + 1}: " if mark else ""
            problem = getattr(exc, "problem", None) or str(exc)
            raise ParseError(
                f"{path!r} isn't valid YAML: {where}{problem}",
                hint=f"Fix the syntax error in {path} and run again.",
            ) from exc

    def data(self, source: str) -> object:
        """Parse ``source`` into plain data: merges (``<<``) and aliases resolved, and a
        scalar with a custom tag as a :class:`_Tagged`. Tags on mappings and sequences are
        left out.

        ruamel.yaml's safe loader would do the rest, but stops at a tag it doesn't know.
        """
        data = _plain(_ruamel("").YAML(typ="rt").load(source))
        return {} if data is None else data  # an empty file is an empty mapping

    def check_shared(
        self,
        parent: MutableMapping[str, Any],
        key: str,
        op: ConfigOp,
        depth: int,
        *,
        within: bool,
    ) -> None:
        """A value merged in with ``<<``, or anchored and used elsewhere, isn't changed.

        Replacing a merged value is fine: the mapping gets its own value, as YAML means.

        Raises:
            ConflictError: naming the anchor.
        """
        name = format_key(op.keys[:depth])
        own = getattr(parent, "_ok", None)
        if own is not None and key not in own:  # merged in from another mapping
            if not within:
                return
            source = next(m for m in parent.merge if key in m)  # type: ignore[attr-defined]
            anchor = _anchor(source)
            if anchor is None:  # a mapping written in place, used only here
                return
            reason = f"{name} is merged in with << from &{anchor}"
        else:
            value = parent[key]
            anchor = _anchor(value)
            if anchor is None or _uses(self._document, value) < 2:
                return
            reason = f"{name} is anchored as &{anchor} and used elsewhere"
        raise ConflictError(
            f"{type(op).__name__} {op.path!r}: {reason}, so joinwright won't change"
            f" {format_key(op.keys)}: the change would apply everywhere &{anchor} is used",
            hint=f"Make the change to {op.path} by hand.",
        )

    def new_table(self, chain: Chain, key: str, *, last: bool) -> None:
        """An empty block mapping, or flow mapping inside a flow mapping."""
        parent = chain[-1][0]
        table = _ruamel("").CommentedMap()
        if _flow(parent):
            table.fa.set_flow_style()
        parent[key] = table

    def new_value(self, value: ConfigValue, parent: object) -> object:
        """``value`` as ruamel.yaml data; flow style inside flow style."""
        ruamel = _ruamel("")
        if isinstance(value, Mapping | tuple):
            item: Any = (
                ruamel.CommentedMap() if isinstance(value, Mapping) else ruamel.CommentedSeq()
            )
            if _flow(parent):
                item.fa.set_flow_style()
            if isinstance(value, Mapping):
                for key, child in value.items():
                    item[key] = self.new_value(child, item)
            else:
                item.extend(self.new_value(child, item) for child in value)
            return item
        return value

    def restyle(self, item: object, existing: object) -> object:
        """A string replacing a quoted string gets the same quotes."""
        return _quoted_like(item, [existing])

    def append(self, array: Any, op: AppendToArray | AddDependency) -> None:
        """Append to a sequence; a string gets the quotes of the strings there, if they agree."""
        array.append(_quoted_like(self.new_value(op.value, array), list(array)))

    def _yaml(self, source: str, path: str, indentation: tuple[int, int, int] | None = None) -> Any:
        """A round-trip ruamel.yaml instance, set up for the layout of ``source``."""
        yaml = _ruamel(path).YAML(typ="rt")
        yaml.preserve_quotes = True
        yaml.width = 4096  # never wrap long lines
        mapping, sequence, offset = indentation or _indentation(source)
        yaml.indent(mapping=mapping, sequence=sequence, offset=offset)
        yaml.explicit_start = source.lstrip().startswith("---")
        return yaml


def _keep_anchors(node: object) -> None:
    """Have ruamel.yaml write each anchor in ``node``, also one that isn't used any more."""
    if _anchor(node) is not None:
        node.anchor.always_dump = True  # type: ignore[attr-defined]
    for child in _children(node):
        _keep_anchors(child)


def _children(node: object) -> list[object]:
    if isinstance(node, Mapping):
        return [node[key] for key in getattr(node, "_ok", node)]
    return list(node) if isinstance(node, list) else []


def _cut_block(source: str, parents: list[Any], keys: list[Any]) -> str | None:
    """``source`` without the lines of ``parents[-1][keys[-1]]``.

    ``None`` if it's in a flow mapping or sequence, or shares a line with something else.
    """
    parent: Any = parents[-1]
    key = keys[-1]
    lines = split_lines(source)
    start, column = _position(parent, key)
    before = lines[start][:column]
    if isinstance(parent, list) and re.fullmatch(r" *- +", before):
        column = before.index("-")
    elif isinstance(parent, list) or before.strip():
        return None
    if _flow(parent):
        return None
    below = next(
        (i for i in range(start + 1, len(lines)) if _ends_before(lines[i], column, parent)),
        len(lines),
    )
    end = end_of_value(lines, start, below)
    if len(parent) > 1 or len(parents) == 1:
        return "".join(
            cut_lines(lines, start, end, first=_is_first(lines, start, column, parent, key))
        )
    above, name = parents[-2], keys[-2]  # it's the only one in there
    heading = above.lc.key(name)[0]
    match = _HEADING.fullmatch(lines[heading])
    if match is None:
        return None
    lines[heading] = f"{match[1]} {'[]' if isinstance(parent, list) else '{}'}{match[2]}"
    return "".join([*lines[:start], *lines[end:]])


def _is_first(lines: Sequence[str], start: int, column: int, parent: Any, key: Any) -> bool:
    """Whether ``key``, at ``column`` of line ``start``, is the first thing in ``parent``."""
    if isinstance(parent, list):
        return bool(key == 0)
    if key != next(own for own in parent if own in parent._ok):
        return False
    for line in reversed(lines[:start]):  # ruamel.yaml doesn't say where a << is
        if is_trivia(line):
            continue
        if re.match(r"<<\s*:", line[column:]):
            return False
        if _indent(line) < column:
            break
    return True


def _position(parent: Any, key: Any) -> tuple[int, int]:
    """The line and column of an item of a mapping or sequence."""
    item: tuple[int, int] = (parent.lc.item if isinstance(key, int) else parent.lc.key)(key)
    return item


def _ends_before(line: str, column: int, parent: object) -> bool:
    """Whether ``line`` is past an item of ``parent`` at ``column``, on the lines before it."""
    if isinstance(parent, list):
        return not is_trivia(line) and _indent(line) <= column
    return _is_below(line, column)


_HEADING = re.compile(r"([^#]*:)(\s*(?:#.*)?)", re.DOTALL)


def _dumps(yaml: Any, document: Any) -> str:
    out = io.StringIO()
    yaml.dump(document, out)
    return out.getvalue()


def _plain(node: object) -> object:
    """``node``, from ruamel.yaml's round-trip loader, as plain data."""
    ruamel = _ruamel("")
    if isinstance(node, Mapping):
        return {_plain(key): _plain(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_plain(item) for item in node]
    if isinstance(node, ruamel.comments.TaggedScalar):
        return _Tagged(str(node.tag.value), node.value)
    if isinstance(node, ruamel.scalarbool.ScalarBoolean):
        return bool(node)
    for cls in (str, int, float):  # ruamel.yaml's subclasses, which keep the layout
        if isinstance(node, cls) and not isinstance(node, bool):
            return cls(node)
    return node


def _anchor(node: object) -> str | None:
    """The anchor ``node`` has in the file, without its ``&``."""
    anchor = getattr(node, "anchor", None)
    return getattr(anchor, "value", None)


def _uses(document: object, target: object) -> int:
    """How many times ``target`` is in ``document``: once, plus once for each alias and
    merge of it."""
    seen: set[int] = set()

    def walk(node: object) -> Iterator[object]:
        yield node
        if id(node) in seen:
            return
        seen.add(id(node))
        if isinstance(node, Mapping):
            for merged in getattr(node, "merge", ()):
                yield from walk(merged)
            own = getattr(node, "_ok", node)
            for key in own:
                yield from walk(node[key])
        elif isinstance(node, list):
            for item in node:
                yield from walk(item)

    return sum(node is target for node in walk(document))


def _flow(node: object) -> bool:
    fa = getattr(node, "fa", None)
    return bool(fa is not None and fa.flow_style())


def _quoted_like(item: object, neighbors: list[object]) -> object:
    """``item``, a string, with the quotes all the strings in ``neighbors`` have."""
    if not isinstance(item, str):
        return item
    strings = [neighbor for neighbor in neighbors if isinstance(neighbor, str)]
    kinds = {type(neighbor) for neighbor in strings}
    if len(kinds) != 1:
        return item
    (kind,) = kinds
    scalars = _ruamel("").scalarstring
    quoted = (scalars.SingleQuotedScalarString, scalars.DoubleQuotedScalarString)
    if kind in quoted and "\n" not in item:
        return kind(item)
    return item


def _is_below(line: str, column: int) -> bool:
    """Whether ``line`` is past the value of a key at ``column``, on the lines before it."""
    if is_trivia(line):
        return False
    indent = len(line) - len(line.lstrip(" "))
    is_item = line.lstrip().startswith("- ") or line.strip() == "-"
    return indent < column or (indent == column and not is_item)


_KEY_LINE = re.compile(r"^(?P<indent> *)(?P<dash>- +)?[^\s#][^#]*:\s*(#.*)?$")


def _steps(source: str) -> tuple[list[int], list[int]]:
    """The steps ``source`` indents nested mappings and sequences by, first found first."""
    lines = [
        line
        for line in source.splitlines()
        if line.strip() and not line.lstrip().startswith("#") and "\t" not in line
    ]
    mappings: dict[int, None] = {}
    offsets: dict[int, None] = {}
    for line, following in itertools.pairwise(lines):
        match = _KEY_LINE.match(line)
        if match is None:
            continue
        indent = len(match["indent"]) + len(match["dash"] or "")
        child = len(following) - len(following.lstrip(" "))
        if following.lstrip().startswith("- "):
            if child >= indent:
                offsets[child - indent] = None
        elif child > indent:
            mappings[child - indent] = None
    return list(mappings), list(offsets)


def _indentation(source: str) -> tuple[int, int, int]:
    """``(mapping, sequence, offset)`` for ruamel.yaml: how ``source`` indents, first.

    ``mapping`` is the step to a nested mapping's keys, ``offset`` the step to the dash of
    a nested sequence's items, and ``sequence`` the step to their content.
    """
    return next(_indentations(source))


def _indentations(source: str) -> Iterator[tuple[int, int, int]]:
    """Each ``(mapping, sequence, offset)`` that ``source`` uses, the first found first;
    then each with a sequence's dash at its key's indentation or a mapping step in."""
    mappings, offsets = _steps(source)
    seen = set()
    for mapping in mappings or [2]:
        for offset in [*(offsets or [mapping]), 0, mapping]:
            if (mapping, offset) not in seen:
                seen.add((mapping, offset))
                yield mapping, offset + 2, offset


def _transplant(source: str, baseline: str, edited: str, *, headings: bool = True) -> str | None:
    """``source`` with the change from ``baseline`` to ``edited``, or ``None`` if it can't
    be placed.

    ``baseline`` is ``source`` as ruamel.yaml writes it. A changed range of its lines can
    be carried over when each of its lines is written as it is in ``source``; an insertion,
    when a line beside it is (both, if both are, and together). With ``headings``, an
    insertion goes before the comments that head the next key (:func:`_before_heading`).
    """
    base, new, old = (text.splitlines(keepends=True) for text in (baseline, edited, source))
    where: dict[int, int] = {}  # baseline line -> source line, where they're the same
    for block in difflib.SequenceMatcher(None, base, old, autojunk=False).get_matching_blocks():
        for k in range(block.size):
            where[block.a + k] = block.b + k
    out = list(old)
    changes = difflib.SequenceMatcher(None, base, new, autojunk=False).get_opcodes()
    for tag, i1, i2, j1, j2 in reversed(changes):  # from the end, so positions hold
        if tag == "equal":
            continue
        if i1 < i2:  # replace or delete: every line must be in the source, in a row
            if any(i not in where for i in range(i1, i2)):
                return None
            lines = [where[i] for i in range(i1, i2)]
            if lines != list(range(lines[0], lines[0] + len(lines))):
                return None
            start, end = lines[0], lines[-1] + 1
        else:  # insert between baseline lines i1 - 1 and i1: at least one in the source
            before = where.get(i1 - 1) if i1 > 0 else -1
            after = where.get(i1) if i1 < len(base) else len(old)
            if after is None:
                if before is None:
                    return None
                after = before + 1
            elif before is not None and after != before + 1:
                return None
            start = end = _before_heading(old, after, new[j1:j2]) if headings else after
        out[start:end] = new[j1:j2]
    return "".join(out)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _before_heading(old: list[str], at: int, lines: list[str]) -> int:
    """Where to insert ``lines`` at line ``at`` of ``old``: before the comments and blank
    lines just above it that are less indented than ``lines``.

    ruamel.yaml attaches a comment to the item before it, so writes new items after a
    comment that heads the next key, e.g. ``# Deploy`` before a job.
    """
    content = [line for line in lines if line.strip()]
    if not content:
        return at
    indent = _indent(content[0])
    start = at
    while start > 0:
        line = old[start - 1]
        if line.strip() and not (line.lstrip().startswith("#") and _indent(line) < indent):
            break
        start -= 1
    return start
