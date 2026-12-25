"""Moving a definition that now needs something below it (ADR-0034).

This is the part that's the same in every language: what counts, whether the definition can move,
and what to say. A backend describes the statements of a file as :class:`Item` objects.
"""

import textwrap
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise

from joinwright.anchors import Class, Function, Module, Statement, Variable
from joinwright.backends._cutting import cut_lines, split_lines
from joinwright.ops._code import InsertInto

__all__ = ["Blocked", "Item", "Level", "Ordered", "Target", "in_order", "target_of"]

type Target = Module | Class | Function
type _Names = frozenset[str]

_NONE: _Names = frozenset()


@dataclass(frozen=True, eq=False)
class Item:
    """A statement of a body, or several that share a line.

    Args:
        first: Its first line, with the comments that belong to it.
        end: The line after its last one.
        label: What to call it: ``"function 'g'"``, or its first line.
        code: Its text, without comments above it.
        key: The statements in it, each in a form that's the same for the same code.
        names: The names it defines for the code below it.
        gives: Those, and the ones it changes.
        deletes: The names it deletes.
        certain: The names it needs when it runs.
        maybe: Those it may need: they're in a function that it passes to a call, or calls.
        leads: For each function or class it defines, the names in the code of that.
        definition: The name, if it defines one thing that can be updated by its name.
        region: The marked region it's in.
        empty: The names it defines without a value, as ``let x;`` does in TypeScript.
        starts: Whether nothing else is on its first line, before it.
        ends: Whether nothing else is on its last line, after it.
        semicolon: The line and column where it needs a ``;`` if something is below it that
            ``goes_on``, for code without semicolons.
        goes_on: Whether it could be read as more of the statement above it.
    """

    first: int
    end: int
    label: str
    code: str
    key: tuple[str, ...]
    names: _Names = _NONE
    gives: _Names = _NONE
    deletes: _Names = _NONE
    certain: _Names = _NONE
    maybe: _Names = _NONE
    leads: Mapping[str, _Names] = field(default_factory=dict)
    definition: str | None = None
    region: str | None = None
    empty: _Names = _NONE
    starts: bool = True
    ends: bool = True
    semicolon: tuple[int, int] | None = None
    goes_on: bool = False


@dataclass(frozen=True)
class Level:
    """A body: the module's, or that of a class or function in it.

    Args:
        items: Its statements.
        kind: ``"module"``, ``"class"`` or ``"function"``.
        gap: How many blank lines go between two statements.
        inside: The item that the next level is the body of.
        regions: The line after each marked region's end.
    """

    items: Sequence[Item]
    kind: str
    gap: Callable[[Item, Item], int]
    inside: Item | None = None
    regions: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Blocked:
    """A definition that can't be updated."""

    message: str
    hint: str


@dataclass(frozen=True)
class Ordered:
    """The text with the definitions where they can be, and what to tell the user."""

    text: str
    warnings: tuple[str, ...] = ()
    blocked: tuple[Blocked, ...] = ()


@dataclass(frozen=True)
class _Need:
    name: str
    item: Item  # the first one below that defines it
    certain: bool
    new: bool = True


@dataclass(frozen=True)
class _Move:
    item: Item
    after: Item
    need: _Need


type _Moved = tuple[list[Item], list[_Move]]


def target_of(op: InsertInto) -> Target:
    """The anchor whose body the code goes into."""
    if op.position in ("start", "end"):
        assert isinstance(op.anchor, Module | Class | Function)
        return op.anchor
    assert isinstance(op.anchor, Class | Function | Variable | Statement)
    return op.anchor.within or Module()


def in_order(
    before: str,
    after: str,
    ops: Sequence[InsertInto],
    *,
    levels: Callable[[str, Target], Sequence[Level] | None],
    keys: Callable[[InsertInto], tuple[str, ...]],
    differs: str,
) -> Ordered:
    """Move each definition that a run updated to below what it now needs.

    Args:
        before: The file's text before the run.
        after: And after it.
        ops: What the run inserts in the file.
        levels: The bodies from the module down to the one an anchor names, or ``None`` if they
            can't be told.
        keys: The statements that an operation inserts, as in :attr:`Item.key`.
        differs: What can differ between two statements with the same key, to say in a hint.
    """
    if before == after:
        return Ordered(after)
    warnings: list[str] = []
    blocked: list[Blocked] = []
    targets = dict.fromkeys(target_of(op) for op in ops if len(keys(op)) == 1)
    for target in targets:
        old, new = levels(before, target), levels(after, target)
        if old is None or new is None:
            continue
        own = {key for op in ops if target_of(op) == target for key in keys(op)}
        updated = {}
        for item in new[-1].items:
            if item.definition is None or item.key[0] not in own:
                continue
            same = [o for o in old[-1].items if o.definition == item.definition]
            # A getter and its setter share a name, but not what they're called.
            same.sort(key=lambda o: o.label != item.label)
            if same and all(o.key != item.key for o in same):
                updated[item] = same[0]
        if updated:
            body = _Body(ops[0].path, before, after, old, new, updated, ops, keys, differs)
            after = body.arranged()
            warnings += body.warnings
            blocked += body.blocked
    return Ordered(after, tuple(dict.fromkeys(warnings)), tuple(dict.fromkeys(blocked)))


class _Body:
    """The body that the updated definitions are in."""

    def __init__(
        self,
        path: str,
        before: str,
        after: str,
        old: Sequence[Level],
        new: Sequence[Level],
        updated: Mapping[Item, Item],
        ops: Sequence[InsertInto],
        keys: Callable[[InsertInto], tuple[str, ...]],
        differs: str,
    ) -> None:
        self._path = path
        self._differs = differs
        self._after = after
        self._updated = updated
        self._levels = new
        self._level = new[-1]
        self._ops = [(op, keys(op)) for op in ops]
        self._was = {key for level in old for item in level.items for key in item.key}
        self._is = {key for level in new for item in level.items for key in item.key}
        self._old = [item for level in old for item in level.items]
        self._new = [item for level in new for item in level.items]
        self._old_regions = {name for level in old for name in level.regions}
        self._leads: dict[str, set[str]] = {}
        for level in new:
            for item in level.items:
                for name, inside in item.leads.items():
                    self._leads.setdefault(name, set()).update(inside)
        self._leading: dict[str, set[str]] = {}
        self.warnings: list[str] = []
        self.blocked: list[Blocked] = []

    def arranged(self) -> str:
        """The text with every definition that can move below what it needs."""
        order = list(self._level.items)
        moves: list[_Move] = []
        for item in reversed(list(self._updated)):
            self._look_outside(item)
            order, more = self._placed(item, order)
            moves += more
        last = {move.item: move for move in moves}
        for item in self._updated:
            if item in last:
                need = last[item].need
                what = "needs" if need.certain else "may need"
                if need.new:
                    what = "now needs" if need.certain else "may now need"
                self.warnings.append(
                    f"moved {item.label} in {self._path} below {need.name}, which it {what}."
                )
        return self._text(moves) if moves else self._after

    # --- what it needs ----------------------------------------------------------------

    def _needs(self, item: Item, order: Sequence[Item], moved: Iterable[Item] = ()) -> list[_Need]:
        """What ``item`` needs that's below it now, from the top down."""
        index = order.index(item)
        found = []
        for name in sorted(item.certain | item.maybe):
            below = [other for other in order[index + 1 :] if name in other.names]
            if name in item.names or not below:
                continue
            above = any(name in other.names for other in order[:index])
            certain = name in item.certain
            new = self._is_new(item, name, certain=certain, above=above)
            if new or (certain and not above and _first(name, below) in moved):
                found.append(_Need(name, _first(name, below), certain, new))
        return sorted(found, key=lambda need: order.index(need.item))

    def _is_new(self, item: Item, name: str, *, certain: bool, above: bool) -> bool:
        """Whether the old version of ``item`` got on without ``name``."""
        old = self._updated[item]
        if name in old.certain:
            return False
        return name not in old.maybe or (certain and not above)

    def _look_outside(self, item: Item) -> None:
        """For a definition in a class: whether it needs something below that class."""
        depth = len(self._levels) - 1
        if self._levels[depth].kind != "class":
            return
        while self._levels[depth].kind == "class":  # a class can't see the names of one around it
            depth -= 1
        level = self._levels[depth]
        holder = level.inside
        assert holder is not None
        index = level.items.index(holder)
        needed = []
        for name in sorted(item.certain | item.maybe):
            below = [other for other in level.items[index + 1 :] if name in other.names]
            if not below or any(name in other.names for other in self._level.items):
                continue
            above = any(name in other.names for other in level.items[:index])
            certain = name in item.certain
            if name not in item.names and self._is_new(item, name, certain=certain, above=above):
                needed.append(_Need(name, _first(name, below), certain))
        needed.sort(key=lambda need: level.items.index(need.item))
        certain_ones = [need for need in needed if need.certain]
        for need in [*certain_ones[:1], *(need for need in needed if not need.certain)]:
            reason = f"it's in {holder.label}, which is above {need.name}"
            self._stay(item, need, reason, certain_ones, level, holder)

    # --- where it can go --------------------------------------------------------------

    def _placed(self, item: Item, order: list[Item], moved: tuple[Item, ...] = ()) -> _Moved:
        """``order`` with ``item`` below what it needs, as far as that's possible."""
        needs = self._needs(item, order, moved)
        certain = [need for need in needs if need.certain]
        maybe = [need for need in needs if not need.certain]
        result: _Moved = (order, [])
        reached: list[_Need] = []
        for number, need in enumerate([*certain, *maybe]):
            attempt = self._attempt(item, order, [*reached, need], needs)
            if not isinstance(attempt, str):
                result = attempt
                reached.append(need)
                continue
            if need.certain:
                self._stay(item, need, attempt, certain)
                return order, []
            for further in maybe[number - len(certain) :]:  # they're no easier to reach
                self._stay(item, further, attempt)
            break
        return result

    def _attempt(
        self, item: Item, order: list[Item], wanted: Sequence[_Need], needs: Sequence[_Need]
    ) -> _Moved | str:
        """``order`` with ``item`` below everything in ``wanted``, or why it can't be there."""
        start = order.index(item)

        def place(need: _Need) -> int:
            region = need.item.region
            if region is None or region == item.region:
                return order.index(need.item)
            return max(i for i, other in enumerate(order) if other.region == region)

        need = max(wanted, key=place)
        goal = place(need)
        if item.region is not None and order[goal].region != item.region:
            return f"it's in the region {item.region!r}"
        while not order[goal].ends and goal + 1 < len(order) and not order[goal + 1].starts:
            goal += 1
        if not (item.starts and item.ends):
            return "there's other code on its line"
        if not order[goal].ends:
            return f"there's other code on the line of {order[goal].label}"
        for each in needs:
            if order.index(each.item) <= goal and self._comes_back(each.item, item, order):
                return f"{each.item.label} needs it too"
        followers = []
        for other in order[start + 1 : goal + 1]:
            assert item.definition is not None
            if other in self._updated and item.definition in other.certain:
                followers.append(other)
            elif reason := self._in_the_way(other, item, order, needs):
                return reason
        result = [*order[:start], *order[start + 1 : goal + 1], item, *order[goal + 1 :]]
        moves = [_Move(item, order[goal], need)]
        for follower in reversed(followers):
            blocked, warnings = list(self.blocked), list(self.warnings)
            result, more = self._placed(follower, result, (item, *followers))
            if result.index(follower) < result.index(item):
                self.blocked, self.warnings = blocked, warnings
                return f"{follower.label}, in between, uses {item.definition}"
            moves += more
        return result, moves

    def _in_the_way(
        self, other: Item, item: Item, order: Sequence[Item], needs: Sequence[_Need]
    ) -> str | None:
        """Why ``item`` can't move past ``other``."""
        name = item.definition
        assert name is not None
        way = self._way(other, name)
        if way is not None:
            text = f"{other.label}, in between, uses {way[0]}"
            if len(way) > 1:
                text += f", which leads to {name}"
            if len(way) > 2:
                text += f" through {_listed(way[1:-1])}"
            return text
        start = order.index(item)
        for changed in sorted(other.gives | other.deletes):
            deletes = changed in other.deletes
            what = f"deletes {changed}" if deletes else f"gives {changed} a new value"
            if changed == name:
                return f"{other.label}, in between, {what}"
            if changed not in item.certain | item.maybe:
                continue
            below = [o for o in order[start + 1 :] if changed in o.names]
            first = _first(changed, below) if below else None
            moves_for = any(need.name == changed for need in needs)
            above = any(changed in o.names for o in order[:start])
            harmless = not deletes and (moves_for or not above)
            if other is not first:  # what's before the first value makes no difference to it
                later = order.index(first) if first is not None else -1
                harmless = not above and order.index(other) < later
            if not harmless:
                return f"{other.label}, in between, {what}, and {name} needs that too"
        return None

    def _leading_to(self, name: str) -> set[str]:
        """``name``, and each function and class that leads to it."""
        if name not in self._leading:
            users: dict[str, list[str]] = {}
            for user, inside in self._leads.items():
                for used in inside:
                    users.setdefault(used, []).append(user)
            found, todo = {name}, [name]
            for used in todo:
                more = [user for user in users.get(used, ()) if user not in found]
                found.update(more)
                todo += more
            self._leading[name] = found
        return self._leading[name]

    def _way(self, item: Item, name: str) -> list[str] | None:
        """How ``item`` gets to ``name`` when it runs: the names in between, ``name`` included."""
        if self._leading_to(name).isdisjoint(item.certain | item.maybe):
            return None
        ways = {used: [used] for used in sorted(item.certain | item.maybe)}
        todo = deque(ways)
        while name not in ways:
            used = todo.popleft()
            for inner in sorted(self._leads.get(used, ())):
                if inner not in ways:
                    ways[inner] = [*ways[used], inner]
                    todo.append(inner)
        return ways[name]

    def _reached(self, item: Item, without: _Names = _NONE) -> set[str]:
        """Every name that ``item`` uses when it runs, also through functions and classes."""
        names = set(item.certain | item.maybe)
        todo = list(names - without)
        for used in todo:
            more = self._leads.get(used, set()) - names
            names |= more
            todo += more - without
        return names

    def _comes_back(self, item: Item, start: Item, order: Sequence[Item]) -> bool:
        """Whether ``item``, below ``start``, needs ``start`` itself, maybe through others."""
        index = order.index(start)
        seen, todo = {item}, [item]
        for current in todo:
            names = self._reached(current)
            if names & start.names:
                return True
            for name in names:
                if any(name in other.names for other in order[:index]):
                    continue
                below = next((o for o in order[index + 1 :] if name in o.names), None)
                if below is not None and below not in seen:
                    seen.add(below)
                    todo.append(below)
        return False

    # --- what to say ------------------------------------------------------------------

    def _stay(
        self,
        item: Item,
        need: _Need,
        reason: str,
        certain: Sequence[_Need] = (),
        level: Level | None = None,
        holder: Item | None = None,
    ) -> None:
        """Say why ``item`` stays above ``need``: in a conflict, or a warning if it may not need it.

        Args:
            item: The definition.
            need: What it needs.
            reason: What stands in the way.
            certain: Everything that it's sure to need, for the hint.
            level: The body that ``need`` is in.
            holder: ``item``, or the class in that body that it's in.
        """
        level, holder = level or self._level, holder or item
        where = holder.label
        if holder.region is not None and need.item.region != holder.region:
            where = f"the region {holder.region!r}"
        if not need.certain:
            self.warnings.append(
                f"{item.label} in {self._path} may now need {need.name}, which is defined below it."
                f" It wasn't moved, since {reason}. If {self._path} fails, move {need.name} above"
                f" {where}."
            )
            return
        added = self._existing(need.item, need.name) is None
        how = "this run would add" if added else "is defined"
        first, more = self._hint(level, holder, [other.name for other in certain], where)
        self.blocked.append(
            Blocked(
                f"{self._path}: {item.label} now needs {need.name}, which {how} below it. It can't"
                f" move there, since {reason}.",
                f"{first} --overwrite can't replace it.{more}",
            )
        )

    def _hint(
        self, level: Level, holder: Item, names: Sequence[str], where: str
    ) -> tuple[str, str]:
        """What to put above ``holder`` so that the next run doesn't stop for it again."""
        items = level.items
        skip = [holder]
        if where != holder.label:
            skip = [item for item in items if item.region == holder.region]
        start = items.index(skip[0])
        own = frozenset(name for item in skip for name in item.names)
        rest = [item for item in items[start + 1 :] if item not in skip]
        picked: set[Item] = set()
        todo: list[tuple[str, Item | None]] = [(name, None) for name in names]
        for name, user in todo:
            below = [item for item in rest if name in item.names]
            if user is not None:  # it uses what's above it
                below = [item for item in below if items.index(item) < items.index(user)]
            if not below:
                continue
            above = any(name in item.names for item in items[:start])
            begin = start if above else items.index(below[0])
            last = items.index(below[-1])
            for index, item in enumerate(items[start + 1 : last], start + 1):
                what = None
                if item in skip or item in below:
                    continue
                if name in item.deletes:
                    what = "deletes"
                elif index > begin and name in self._reached(item, own):
                    what = "uses"
                if what is not None:
                    return (
                        f"{name} has more than one value in {self._path}, and {self._called(item)}"
                        f" {what} it in between, so moving them would change that. In the"
                        f" generator, give {holder.label} a name of its own for what it needs.",
                        "",
                    )
            for item in below:
                for part in self._together(item, rest):
                    if part in picked:
                        continue
                    picked.add(part)
                    reached = self._reached(part)
                    if reached & own:
                        return (
                            f"No order of the two works, since {part.label} needs"
                            f" {holder.label} itself, so change the generator.",
                            "",
                        )
                    todo += [(other, part) for other in sorted(reached)]
        return self._shown([item for item in rest if item in picked], names, items[:start], where)

    def _together(self, item: Item, items: Sequence[Item]) -> list[Item]:
        """``item``, and what has to stay next to it: a region, or what the same operation adds."""
        if item.region is not None:
            return [other for other in items if other.region == item.region]
        if (op := self._adding(item)) is not None:
            keys = dict(self._ops)[op]
            return [other for other in items if set(other.key) <= set(keys)]
        return [item]

    def _adding(self, item: Item) -> InsertInto | None:
        """The operation of this run that added ``item``."""
        if set(item.key) <= self._was:
            return None
        return next((op for op, keys in self._ops if set(item.key) <= set(keys)), None)

    def _existing(self, item: Item, name: str | None = None) -> Item | None:
        """What ``item`` was before the run, which may have put it in the place of that."""
        if set(item.key) <= self._was:
            number = [other for other in self._new if other.key == item.key].index(item)
            same = [other for other in self._old if other.key == item.key]
            return next(iter(same[number:]), item)
        names = item.names if name is None else {name}
        return next((o for o in self._old if names & o.names and not set(o.key) <= self._is), None)

    def _shown(
        self, items: Sequence[Item], names: Sequence[str], above: Sequence[Item], where: str
    ) -> tuple[str, str]:
        lines = split_lines(self._after)
        there: dict[object, str] = {}  # what to call it
        parts: dict[object, str] = {}  # its code
        for item in items:
            was = self._existing(item)
            if item.region is not None:
                begin, end = _region_lines(lines, item.region, self._levels)
                parts[item.region] = "".join(lines[begin:end])
                if item.region in self._old_regions:
                    there[item.region] = f"the region {item.region!r}, with its markers"
            elif was is not None:
                parts[item] = was.code
                there[item] = self._called(was)
            else:
                op = self._adding(item)
                parts[op or item] = item.code if op is None else op.code
        if len(there) == len(parts):
            order = ", in this order," if len(there) > 1 else ""
            what = _listed(list(there.values()))
            return f"Move {what} above {where} in {self._path}{order} and run again.", ""
        code = "\n".join(textwrap.dedent(part).strip("\n") for part in parts.values())
        rest = ", remove what's there of it further down," if there else ""
        first = f"Put this above {where} in {self._path}{rest} and run again."
        more = (
            f"\n{textwrap.indent(code, '  ')}\nIt has to be the same code, or the run still adds"
            f" its own below. Only {self._differs} can differ."
        )
        for name in names:
            values = (item for item in reversed(above) if name in item.names - item.empty)
            other = next(values, None)
            adds = any(name in item.names and self._existing(item) is None for item in items)
            if other is not None and adds:
                more += f" The {other.label} above it isn't the same."
        return first, more

    def _called(self, item: Item) -> str:
        """The label of ``item``, which was there before, with its line if that isn't clear."""
        size = len(split_lines(item.code))
        clear = item.definition is not None or size == 1
        if clear and sum(other.label == item.label for other in self._old) == 1:
            return item.label
        return f"{item.label} (line {item.end - size + 1})"

    # --- the text ---------------------------------------------------------------------

    def _text(self, moves: Sequence[_Move]) -> str:
        """The text after ``moves``. Only the lines of what moves, and blank ones, change."""
        lines: list[str] = [_Line(line) for line in split_lines(self._after)]
        ends = self._after.endswith("\n")
        if not ends:
            lines[-1] = _Line(lines[-1] + "\n")
        gap = self._level.gap
        original = list(lines)
        spans = {item: (lines[item.first], lines[item.end - 1]) for item in self._level.items}
        closing = {name: lines[end - 1] for name, end in self._level.regions.items()}
        order = list(self._level.items)

        def at(line: str) -> int:
            return next(i for i, other in enumerate(lines) if other is line)

        for move in moves:
            item, after = move.item, move.after
            index = order.index(item)
            start, end = (at(line) for line in spans[item])
            block = lines[start : end + 1]
            beside = [*order[max(index - 1, 0) : index], order[index + 1]]
            lines = cut_lines(
                lines,
                start,
                end + 1,
                first=self._level.kind != "module" and index == 0,
                spaced=len(beside) == 2
                and not gap(beside[0], beside[1])
                and bool(gap(beside[0], item) or gap(item, beside[1])),
            )
            order.remove(item)
            position = order.index(after) + 1
            order.insert(position, item)
            last = spans[after][1]
            if after.region is not None and after.region != item.region:
                last = closing[after.region]
            here = at(last) + 1
            following = here
            while following < len(lines) and not lines[following].strip():
                following += 1
            spaces = lines[here:following]
            if position + 1 < len(order):
                spaces += [_Line("\n")] * (gap(item, order[position + 1]) - len(spaces))
            lines[here:following] = [*[_Line("\n")] * gap(after, item), *block, *spaces]
        for one, other in pairwise(order):
            if one.semicolon is not None and other.goes_on:
                row, column = one.semicolon
                line = original[row]
                lines[at(line)] = f"{line[:column]};{line[column:]}"
        text = "".join(lines)
        return text if ends else text.removesuffix("\n")


class _Line(str):
    """A line that's told apart from others with the same text."""

    __slots__ = ()


def _first(name: str, items: Sequence[Item]) -> Item:
    """The first of ``items``, which all define ``name``, that gives it a value, if one does."""
    return next((item for item in items if name not in item.empty), items[0])


def _region_lines(lines: Sequence[str], name: str, levels: Sequence[Level]) -> tuple[int, int]:
    end = next(level.regions[name] for level in levels if name in level.regions)
    begin = next(i for i in range(end - 1, -1, -1) if f"BEGIN joinwright:{name}" in lines[i])
    return begin, end


def _listed(names: Sequence[str]) -> str:
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)
