"""The YAML edit backend: config ops on ``.yaml`` and ``.yml`` files (ADR-0020).

It needs ruamel.yaml, from the ``yaml`` extra: ``pip install 'joinwright[yaml]'``. Without
it, editing a YAML file is a :class:`~joinwright.errors.BackendError` saying so, before
anything is changed; nothing else needs it.

ruamel.yaml keeps comments, key order and quotes, but writes a whole file with one
indentation, which isn't always the file's own. So the edit isn't written as ruamel.yaml
writes the file: the file is written by ruamel.yaml twice, before and after the edit, and
only the lines that differ are carried over into the file as it was. Each of those lines
is placed between lines that ruamel.yaml writes as they are in the file. When they can't
be, e.g. inside a part written in another layout, the file is written as ruamel.yaml
writes it; the data check (ADR-0019) applies to both.

New mappings and sequences are written in block style, or in flow style
(``{a: 1}``, ``[a, b]``) inside one written in flow style. A string appended next to
quoted strings, or replacing one, gets the same quotes.
"""

import difflib
import io
import itertools
import re
from collections.abc import Mapping, MutableMapping
from typing import Any

from joinwright.backends._config import Chain, ConfigBackend, same_value
from joinwright.errors import BackendError, ConflictError, ParseError
from joinwright.ops.config import AppendToArray, ConfigValue, SetKey, format_key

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


class YamlBackend(ConfigBackend):
    """Applies :class:`~joinwright.ops.SetKey` and :class:`~joinwright.ops.AppendToArray`
    to YAML files."""

    name = "yaml"
    extensions = (".yaml", ".yml")
    table = "mapping"
    array = "sequence"

    def load(self, source: str, path: str) -> Any:
        """Parse ``source`` keeping its layout; an empty file is an empty mapping."""
        documents = list(self._yaml(source, path).load_all(source))
        if len(documents) > 1:
            return _Documents(documents)
        if not documents or documents[0] is None:
            return _ruamel(path).CommentedMap()
        return documents[0]

    def root(self, document: Any, op: SetKey | AppendToArray) -> MutableMapping[str, Any]:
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
        return super().root(document, op)

    def dump(self, document: Any, source: str) -> str:
        """Carry the lines the edit changed into ``source``; see the module docstring.

        The indentation found in ``source`` is tried first; a file that indents sequences
        in more than one way may need another.
        """
        mapping, _sequence, offset = _indentation(source)
        first = None
        for step in dict.fromkeys((offset, 0, mapping)):
            yaml = self._yaml(source, "", (mapping, step + 2, step))
            edited = _dumps(yaml, document)
            first = first or edited
            text = _transplant(source, _dumps(yaml, self.load(source, "")), edited)
            if text is not None and same_value(self.data(text), self.data(edited)):
                return text
        assert first is not None
        return first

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
        """Parse ``source`` into plain data with ruamel.yaml's safe loader."""
        data = _ruamel("").YAML(typ="safe", pure=True).load(source)
        return {} if data is None else data  # an empty file is an empty mapping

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

    def append(self, array: Any, op: AppendToArray) -> None:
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


def _dumps(yaml: Any, document: Any) -> str:
    out = io.StringIO()
    yaml.dump(document, out)
    return out.getvalue()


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


_KEY_LINE = re.compile(r"^(?P<indent> *)(?P<dash>- +)?[^\s#][^#]*:\s*(#.*)?$")


def _indentation(source: str) -> tuple[int, int, int]:
    """``(mapping, sequence, offset)`` for ruamel.yaml: how ``source`` indents.

    ``mapping`` is the step to a nested mapping's keys, ``offset`` the step to the dash of
    a nested sequence's items, and ``sequence`` the step to their content.
    """
    lines = [
        line
        for line in source.splitlines()
        if line.strip() and not line.lstrip().startswith("#") and "\t" not in line
    ]
    mapping = offset = None
    for line, following in itertools.pairwise(lines):
        match = _KEY_LINE.match(line)
        if match is None:
            continue
        indent = len(match["indent"]) + len(match["dash"] or "")
        child = len(following) - len(following.lstrip(" "))
        if following.lstrip().startswith("- "):
            if offset is None and child >= indent:
                offset = child - indent
        elif mapping is None and child > indent:
            mapping = child - indent
        if mapping is not None and offset is not None:
            break
    mapping = mapping or 2
    offset = mapping if offset is None else offset
    return mapping, offset + 2, offset


def _transplant(source: str, baseline: str, edited: str) -> str | None:
    """``source`` with the change from ``baseline`` to ``edited``, or ``None`` if it can't
    be placed.

    ``baseline`` is ``source`` as ruamel.yaml writes it. A changed range of its lines can
    be carried over when each of its lines, and the lines on either side of an insertion,
    are written as they are in ``source``.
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
        else:  # insert between baseline lines i1 - 1 and i1
            if (i1 > 0 and i1 - 1 not in where) or (i1 < len(base) and i1 not in where):
                return None
            before = where[i1 - 1] if i1 > 0 else -1
            after = where[i1] if i1 < len(base) else len(old)
            if after != before + 1:
                return None
            start = end = after
        out[start:end] = new[j1:j2]
    return "".join(out)
