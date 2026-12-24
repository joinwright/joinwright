"""What config backends share: finding a key path and applying config ops (ADR-0019).

Each format's backend parses the file into a document of mappings and lists that keeps
its comments and layout (tomlkit, ruamel.yaml, or joinwright's own for JSON), and says
how to make new tables, arrays and values in it. The rules for :class:`SetKey` and
:class:`AppendToArray` are the same for every format, and live here.
"""

import json
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Iterator, Mapping, MutableMapping, MutableSequence, Sequence
from typing import Any

from joinwright._plan import Operation
from joinwright.backends._regions import moved_out
from joinwright.errors import BackendError, ConflictError, ParseError
from joinwright.ops._config import AddDependency, AppendToArray, ConfigValue, SetKey, format_key
from joinwright.ops._region import MARKER

__all__ = [
    "FENCE",
    "Chain",
    "ConfigBackend",
    "ConfigOp",
    "end_of_value",
    "is_trivia",
    "last_index",
    "plain",
    "same_value",
    "show",
    "unfenced",
]

type ConfigOp = SetKey | AppendToArray | AddDependency
"""An op a config backend may apply. Only the TOML backend supports ``AddDependency``."""

type Chain = Sequence[tuple[MutableMapping[str, Any], str]]
"""The tables from the top of a document down to a key: each table, and its key in it."""


class ConfigBackend(ABC):
    """An edit backend for a config format, applying :class:`SetKey` and :class:`AppendToArray`.

    Subclasses parse and write the format, and make its tables, arrays and values.
    """

    name: str
    extensions: tuple[str, ...]
    table: str = "table"
    """What the format calls a mapping, for messages: ``"table"``, ``"object"``."""
    array: str = "array"
    """What the format calls a list, for messages."""
    comments: bool = True
    """Whether the format has comments, and so marked regions."""

    def supports(self, op: Operation) -> bool:
        """Return whether ``op`` is a config op."""
        return isinstance(op, SetKey | AppendToArray)

    def apply(self, source: str, op: Operation) -> str:
        """Return ``source`` with the config op ``op`` applied.

        Raises:
            ConflictError: if a key on the way isn't a table, or ``op`` conflicts with the
                value that's there.
        """
        assert isinstance(op, SetKey | AppendToArray | AddDependency)
        if isinstance(op, SetKey) and op.replace:
            fenced = self.fence(source, op)
            if fenced is not None:
                text = self._edit(fenced, op)
                if text == fenced:
                    return source
                text = unfenced(text)
                self._check(source, text, op)
                return text
        return self._edit(source, op)

    def _edit(self, source: str, op: ConfigOp) -> str:
        document = self.load(source, op.path)
        root = self.root(document, op)
        sections: list[tuple[str, ...]] = []
        parent = self._parent(root, op, sections)
        key = op.keys[-1]
        if isinstance(op, SetKey):
            changed = self._set(parent, key, op, sections)
        else:
            changed = self._append(parent, key, op)
        if not changed:
            return source
        self.finish(root, sections)
        text = self.dump(document, source)
        if self.comments:
            text = moved_out(source, text)
        self._check(source, text, op)
        return text

    def remove(self, source: str, op: Operation) -> str:
        """Return ``source`` without the key ``op`` set, or the element it appended.

        The table or array it was in stays, also if it's empty now.

        Raises:
            ConflictError: with the reason, if it has to stay.
        """
        if not isinstance(op, SetKey | AppendToArray):
            raise ConflictError("it's a dependency")
        try:
            text = self.cut(source, op)
            self.validate(text, op.path)
            left = self.data(text)
            # In TOML, [a.b] is all there may be of a.
            same = any(
                same_value(left, _without(self.data(source), op, empty=empty))
                for empty in (True, False)
            )
        except (ParseError, BackendError):  # the library can't write it
            same = False
        if not same:
            raise ConflictError("joinwright can't remove it without changing something else")
        if self.comments:
            lost = _comments(source) - _comments(text) - _comments("\n".join(_strings(op.value)))
            if lost:
                raise ConflictError("there are comments in it that joinwright didn't write")
        return text

    @abstractmethod
    def cut(self, source: str, op: SetKey | AppendToArray) -> str:
        """``source`` without what ``op`` set or appended, which is there.

        :meth:`remove` checks the result.
        """

    def identity(self, op: Operation) -> str | None:
        """The key a :class:`SetKey` sets, so the manifest can update its value in place."""
        return f"key {format_key(op.keys)!r}" if isinstance(op, SetKey) else None

    def fence(self, source: str, op: SetKey) -> str | None:
        """``source`` with a line that sets :data:`FENCE` below the value ``op`` replaces.

        The libraries that keep a file's layout take the blank lines and comments below a table
        or list as part of it, so they'd be lost with it. Below a line of their own they stay.
        ``None`` if there's nothing to keep, or the format doesn't need it.
        """
        return None

    @abstractmethod
    def load(self, source: str, path: str) -> Any:
        """Parse ``source`` into a document that keeps its layout."""

    @abstractmethod
    def dump(self, document: Any, source: str) -> str:
        """Write ``document``, parsed from ``source``, back as text."""

    @abstractmethod
    def validate(self, source: str, path: str) -> None:
        """Raise :class:`~joinwright.errors.ParseError` if ``source`` doesn't parse."""

    @abstractmethod
    def data(self, source: str) -> object:
        """Parse ``source``, which is valid, into plain data with a strict parser."""

    def root(self, document: Any, op: ConfigOp) -> MutableMapping[str, Any]:
        """The top-level table of ``document``.

        Raises:
            ConflictError: if the top level isn't a table.
        """
        if not isinstance(document, MutableMapping):
            raise ConflictError(
                f"{type(op).__name__} {op.path!r}: the file is {self.describe(document)},"
                f" not {self.article(self.table)}, so {format_key(op.keys)} can't be"
                f" {_verb(op)}",
                hint=f"Check that {op.path} is the file the generator means to edit.",
            )
        return document

    @abstractmethod
    def new_table(self, chain: Chain, key: str, *, last: bool) -> None:
        """Add an empty table at ``key`` in the last table of ``chain``.

        It's on the way to the key being set: ``last`` is true if the key goes straight
        into it, and false if only another new table does.
        """

    @abstractmethod
    def new_value(self, value: ConfigValue, parent: object) -> object:
        """``value`` as an item of the format, to go into ``parent``."""

    def new_array(self, value: ConfigValue, parent: MutableMapping[str, Any]) -> object:
        """An array holding just ``value``, to go into ``parent``."""
        return self.new_value((value,), parent)

    def finish(  # noqa: B027 - an optional hook, not abstract
        self, root: MutableMapping[str, Any], sections: list[tuple[str, ...]]
    ) -> None:
        """Tidy the document after an edit, before it's written. Does nothing by default.

        ``sections`` has the key path of each table whose end the edit changed: the table
        it added the key to, and a table where it replaced a table with a value.
        """

    def check_shared(  # noqa: B027 - an optional hook, not abstract
        self,
        parent: MutableMapping[str, Any],
        key: str,
        op: ConfigOp,
        depth: int,
        *,
        within: bool,
    ) -> None:
        """Raise :class:`~joinwright.errors.ConflictError` if changing ``parent[key]`` would
        change the file in other places too. Does nothing by default.

        ``parent[key]`` is there, at ``op.keys[:depth]``. ``within`` is true if the edit
        changes something inside it, and false if it replaces it.
        """

    def restyle(self, item: object, existing: object) -> object:
        """``item``, a new value replacing ``existing``, written in its style if it can be."""
        return item

    def append(self, array: MutableSequence[Any], op: AppendToArray | AddDependency) -> None:
        """Append ``op.value`` to ``array``, keeping its layout."""
        array.append(self.new_value(op.value, array))

    def contains(self, array: Sequence[Any], op: AppendToArray | AddDependency) -> bool:
        """Whether what ``op`` appends is already in ``array``: an equal value."""
        return any(same_value(item, op.value) for item in array)

    def describe(self, value: object) -> str:
        """What kind of value ``value`` is, for messages: ``"a string"``, ``"an array"``."""
        value = plain(value)
        if isinstance(value, Mapping):
            return self.article(self.table)
        if isinstance(value, list | tuple):
            return self.article(self.array)
        names = {bool: "a boolean", str: "a string", int: "a number", float: "a number"}
        for cls, name in names.items():
            if isinstance(value, cls):
                return name
        if value is None:
            return "null"
        return self.article(type(value).__name__)

    @staticmethod
    def article(noun: str) -> str:
        """``noun`` with "a" or "an"."""
        return f"an {noun}" if noun[0] in "aeiou" else f"a {noun}"

    def _parent(
        self,
        root: MutableMapping[str, Any],
        op: ConfigOp,
        sections: list[tuple[str, ...]],
    ) -> MutableMapping[str, Any]:
        node = root
        keys = op.keys
        chain: list[tuple[MutableMapping[str, Any], str]] = []
        for depth, key in enumerate(keys[:-1], start=1):
            chain.append((node, key))
            if key not in node:
                last = depth == len(keys) - 1
                self.new_table(chain, key, last=last)
                if last:
                    sections.append(keys[:depth])
            else:
                self.check_shared(node, key, op, depth, within=True)
            child = node[key]
            if not isinstance(child, MutableMapping):
                raise ConflictError(
                    f"{type(op).__name__} {op.path!r}: {format_key(keys[:depth])} is"
                    f" {self.describe(child)}, not {self.article(self.table)}, so"
                    f" {format_key(keys)} can't be {_verb(op)}",
                    hint=f"Change {format_key(keys[:depth])} in {op.path} and run again.",
                )
            node = child
        return node

    def _set(
        self,
        parent: MutableMapping[str, Any],
        key: str,
        op: SetKey,
        sections: list[tuple[str, ...]],
    ) -> bool:
        if key not in parent:
            parent[key] = self.new_value(op.value, parent)
            return True
        existing = parent[key]
        if same_value(existing, op.value):
            return False
        if not op.replace:
            name = format_key(op.keys)
            raise ConflictError(
                f"SetKey {op.path!r}: {name} is already {show(existing)}, not"
                f" {show(op.value)}, and joinwright won't replace a value it didn't set.",
                hint=f"Change or remove {name} in {op.path} and run again.",
            )
        self.check_shared(parent, key, op, len(op.keys), within=False)
        parent[key] = self.restyle(self.new_value(op.value, parent), existing)
        if isinstance(existing, Mapping) and len(op.keys) > 1:
            sections.append(op.keys[:-1])  # a section became a value: the table ends there
        return True

    def _append(
        self, parent: MutableMapping[str, Any], key: str, op: AppendToArray | AddDependency
    ) -> bool:
        if key not in parent:
            parent[key] = self.new_array(op.value, parent)
            return True
        array = parent[key]
        if not isinstance(array, MutableSequence) or isinstance(array, str):
            name = format_key(op.keys)
            raise ConflictError(
                f"{type(op).__name__} {op.path!r}: {name} is {self.describe(array)}, not"
                f" {self.article(self.array)}, so {show(op.value)} can't be appended to it",
                hint=f"Change {name} in {op.path} and run again.",
            )
        if self.contains(array, op):
            return False
        self.check_shared(parent, key, op, len(op.keys), within=True)
        self.append(array, op)
        return True

    def _check(self, source: str, text: str, op: ConfigOp) -> None:
        """Check that ``text`` has the data of ``source`` with ``op`` applied, and no more.

        The libraries that keep a file's layout have quirks; this catches one that would
        change a value the op doesn't touch, e.g. a new section taking in the keys after it.
        """
        expected = _apply_plain(self.data(source), op)
        if not same_value(self.data(text), expected):
            raise BackendError(
                f"{type(op).__name__} {op.path!r}: the {self.name} edit backend would change"
                f" more than {format_key(op.keys)}, so nothing was changed. This is a bug in"
                " joinwright; please report it, with the file.",
                hint=f"Make the change to {op.path} by hand.",
            )


FENCE = "_joinwright_fence_"
"""The key that stands between a value and what's below it: see :meth:`ConfigBackend.fence`."""


def is_trivia(line: str) -> bool:
    """Whether ``line`` is blank or a comment, in TOML and YAML."""
    return not line.strip() or line.lstrip().startswith("#")


def end_of_value(lines: Sequence[str], start: int, end: int) -> int:
    """Where the blank lines and comments at the end of ``lines[start:end]`` begin.

    An ``END`` marker stays with the value if its region's ``BEGIN`` is in it: they go together.
    """
    below = end
    while is_trivia(lines[below - 1]):
        below -= 1
    markers = [MARKER.search(line) for line in lines[start:end]]
    begun = {m["id"] for m in markers[: below - start] if m is not None and m["end"] == "BEGIN"}
    for number in range(below, end):
        marker = markers[number - start]
        if marker is not None and marker["end"] == "END" and marker["id"] in begun:
            below = number + 1
    return below


def unfenced(text: str) -> str:
    """``text`` without its fences, and without a blank line on both sides of where one was."""
    lines: list[str] = []
    after_fence = False
    for line in text.splitlines(keepends=True):
        if FENCE in line:
            after_fence = True
            continue
        if not (after_fence and lines and not line.strip() and not lines[-1].strip()):
            lines.append(line)
        after_fence = False
    return "".join(lines)


def _apply_plain(data: object, op: ConfigOp) -> object:
    """``data``, plain data that ``op`` applies to without a conflict, with ``op`` applied."""
    node: Any = data
    for key in op.keys[:-1]:
        node = node.setdefault(key, {})
    key = op.keys[-1]
    if isinstance(op, SetKey):
        node[key] = op.value
    else:
        node[key] = [*node.get(key, ()), op.value]
    return data


def _without(data: object, op: SetKey | AppendToArray, *, empty: bool) -> object:
    """``data``, plain data that has what ``op`` puts there, without it.

    ``empty`` says whether a table that has nothing else stays.
    """
    chain: list[Any] = [data]
    for key in op.keys[:-1]:
        chain.append(chain[-1][key])
    node = chain[-1]
    key = op.keys[-1]
    if isinstance(op, SetKey):
        del node[key]
    else:
        del node[key][last_index(node[key], op.value)]
    for depth in reversed(range(len(op.keys) - 1)):
        if not empty and not chain[depth + 1]:
            del chain[depth][op.keys[depth]]
    return data


def last_index(array: Sequence[Any], value: object) -> int:
    """Where the last element of ``array`` equal to ``value`` is."""
    return max(index for index, item in enumerate(array) if same_value(item, value))


def _comments(text: str) -> Counter[str]:
    """The lines of ``text`` that only have a comment, or look like it."""
    return Counter(line.strip() for line in text.splitlines() if line.lstrip().startswith("#"))


def _strings(value: object) -> Iterator[str]:
    """The strings in ``value``, whose lines may look like comments."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        yield from _strings(tuple(value.values()))
    elif _is_list(value):
        for item in value:  # type: ignore[attr-defined]
            yield from _strings(item)


def _verb(op: ConfigOp) -> str:
    return "set" if isinstance(op, SetKey) else "appended to"


def plain(value: object) -> object:
    """``value`` as plain Python data: tomlkit items unwrapped; others as they are."""
    unwrap = getattr(value, "unwrap", None)
    return unwrap() if callable(unwrap) else value


def same_value(a: object, b: object) -> bool:
    """Whether ``a`` and ``b`` are the same data.

    Booleans, integers and floats are different kinds of value, so ``1`` isn't ``true`` or
    ``1.0``. Tables are the same if they have the same keys and values, in any order.
    """
    a, b = plain(a), plain(b)
    if isinstance(a, Mapping) or isinstance(b, Mapping):
        return (
            isinstance(a, Mapping)
            and isinstance(b, Mapping)
            and a.keys() == b.keys()
            and all(same_value(a[key], b[key]) for key in a)
        )
    if _is_list(a) or _is_list(b):
        return (
            _is_list(a)
            and _is_list(b)
            and len(a) == len(b)  # type: ignore[arg-type]
            and all(same_value(x, y) for x, y in zip(a, b, strict=True))  # type: ignore[call-overload]
        )
    return _kind(a) == _kind(b) and a == b


def _is_list(value: object) -> bool:
    return isinstance(value, Sequence) and not isinstance(value, str)


def _kind(value: object) -> type:
    for cls in (bool, int, float, str):
        if isinstance(value, cls):
            return cls
    return type(value)


def show(value: object) -> str:
    """``value`` for messages, as JSON: ``"0.1"``, ``["a", "b"]``, ``{"a": 1}``."""
    return json.dumps(_jsonable(plain(value)), ensure_ascii=False)


def _jsonable(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if _is_list(value):
        return [_jsonable(item) for item in value]  # type: ignore[attr-defined]
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)  # dates and times in TOML and YAML
