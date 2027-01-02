"""Whether a function is an allocator: each call gives bytes of a pool that no other call gives and no other code knows.

Nothing in a tree declares its allocators, so the code has to show it. An allocator moves a cursor forward, and gives
the bytes that it moved it over. That makes each call a new object only while all code that knows an address of the pool
is followed too: the cursor moves forward or starts over and is kept nowhere else, no code uses the bytes of the pool
but where it starts over, and no other cursor starts at the same place.

Two things are taken as given. An object ends when its pool starts over, as it does at `free`. Cursors that start at
different places of one pool do not cross, just as an index stays inside its array.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise

from cakeunbake.guard.cflow.evaluate import identity
from cakeunbake.guard.cflow.expressions import COPIES, FILLS
from cakeunbake.guard.cflow.graph import FIELD, GLOBAL, PARAMETER, RETURN, Made
from cakeunbake.guard.cflow.naming import (
    COMMA,
    Once,
    calls,
    is_parameter,
    outside,
    parameter_of,
    parameters,
    plain,
    word_of,
)
from cakeunbake.guard.cflow.paths import Paths, parameter
from cakeunbake.guard.cflow.sums import CALL, GIVE, KEEP, PASS, STORE, TOUCH, Event, Facts, Sum, Trace, origin, symbol
from cakeunbake.guard.cflow.tokens import Cursor, Unfollowed
from cakeunbake.guard.cflow.types import TypeReader
from cakeunbake.guard.cflow.world import FileNames, World

_KEPT = frozenset({GLOBAL, FIELD, "*"})
Given = tuple[int, frozenset[str]]
"""The argument that gives the size of a new object, and the globals that its pool starts from."""


@dataclass(frozen=True)
class Tree:
    """What the proof reads.

    `names` holds what each file sees and `homes` the files of each function. `values` is each declaration that gives a
    global a value, with its file, and `lost` the words of assembly and of code that could not be followed.
    """

    world: World
    names: Mapping[str, FileNames]
    homes: Mapping[str, set[str]]
    values: Sequence[tuple[str, list[str]]]
    lost: frozenset[str]


class Pools:
    """The allocators of one tree."""

    def __init__(self, tree: Tree) -> None:
        self._tree = tree
        self._facts = Facts()
        self._paths = Paths(tree.world, tree.names, self._facts)
        self._words = {key: {word for text in texts for word in text} for key, texts in tree.world.texts.items()}
        self._keys: dict[str, list[str]] = {}
        for key in self._words:
            self._keys.setdefault(plain(key), []).append(key)
        self._proofs = Once(self._prove)
        self._cursors = Once(self._cursor)

    def judge(self, made: Made) -> Given:
        """The size argument and the globals of the pool of a call that gives a new object. Raises `Unfollowed`."""
        sized = [n for n, unit in enumerate(made.units) if unit is not None] or list(range(len(made.units)))
        why = Unfollowed(f"{made.function} moves no cursor over the bytes that it gives")
        for place in sized:
            numbers = tuple((n, one) for n, one in enumerate(made.numbers) if one is not None and n != place)
            try:
                return place, self._proofs.get(self._cursors.get((made.function, place, numbers)))
            except Unfollowed as refusal:
                why = refusal
        raise why

    def _run(self, key: str, numbers: tuple[tuple[int, int], ...] = ()) -> list[Trace]:
        homes = self._tree.homes.get(key, set())
        if len(homes) != 1:
            raise Unfollowed(f"{key} has {len(homes)} bodies")
        try:
            return self._paths.run(key, min(homes), dict(numbers))
        except (Unfollowed, ValueError, RecursionError) as why:
            raise Unfollowed(f"{key} cannot be followed: {why}") from why

    def _cursor(self, call: tuple[str, int, tuple[tuple[int, int], ...]]) -> str:
        """The cursor that a function moves over what it gives."""
        key, place, numbers = call
        found: set[str] = set()
        for trace in self._run(key, numbers):
            gives = [one.value for one in trace if one.kind == GIVE]
            if gives != [Sum()]:
                size = parameter(key, place)
                found.add(self.block(trace, gives[0], symbol(size), {size}) if gives else "")
        if len(found) != 1 or "" in found:
            raise Unfollowed(f"{key} moves no cursor over the bytes that it gives")
        return found.pop()

    def block(self, trace: Trace, start: Sum, length: Sum, sizes: set[str]) -> str:
        """The cursor that a path moves over these bytes, or an empty string. `sizes` names what is never below zero."""
        for name in sorted({one.name for one in trace if one.kind == STORE}):
            moves = [one for one in trace if one.kind == STORE and one.name == name]
            low, high = moves[0].before, moves[-1].value
            if not self._facts.is_positive(high.plus(low, -1), sizes):
                low, high = high, low
            after = self._facts.is_positive(start.plus(low, -1), sizes)
            if after and self._facts.is_positive(high.plus(start, -1).plus(length, -1), sizes):
                return name
        return ""

    # The pool of one cursor.

    def _prove(self, cursor: str) -> frozenset[str]:
        """The globals that the pool of a cursor starts from, when no other code can know what the cursor gives."""
        pool = frozenset({cursor})
        while True:
            one = _Pool(self, cursor, pool)
            grown = one.grown()
            if grown == pool:
                return one.check()
            pool = grown

    def traces(self, pool: frozenset[str]) -> dict[str, list[Trace]]:
        """The paths of every function that names a global of the pool, other than to start it with a call."""
        out: dict[str, list[Trace]] = {}
        roots = dict(parameter_of(name) for name in pool if is_parameter(name))
        for key, texts in self._tree.world.texts.items():
            words = {word_of(name) for name in pool - parameters(pool) if self._sees(key, name)}
            if words & self._words[key]:
                starts = {plain(one): place for one, place in roots.items()}
                left = {word for text in texts for word in outside(text, starts)}
                if words & left:
                    out[key] = self._run(key)
        return out

    def _sees(self, key: str, name: str) -> bool:
        _, _, path = name.partition("@")
        return not path or path in self._tree.homes.get(key, set())

    def starts(self, pool: frozenset[str]) -> Iterator[Event]:
        """The values that declarations and calls give the globals and parameters of a pool."""
        words = {word_of(name) for name in pool - parameters(pool)}
        if words & self._tree.lost:
            raise Unfollowed(f"{min(words & self._tree.lost)} is named where the code cannot be followed")
        for path, tokens in self._tree.values:
            if not words.isdisjoint(tokens):
                yield from self._declared(path, tokens, words)
        for name in sorted(parameters(pool)):
            key, place = parameter_of(name)
            yield from self._passed(name, key, place)

    def _declared(self, path: str, tokens: list[str], words: set[str]) -> Iterator[Event]:
        reader = TypeReader(self._tree.world.types)
        cursor = Cursor(tokens)
        base = reader.specifier(cursor)
        while cursor.peek():
            one = reader.declarator(cursor, base)
            value = cursor.until(COMMA)
            cursor.accept(",")
            takes = not words.isdisjoint(value)
            listed = one.type.is_array or "{" in value
            if takes and listed:
                raise Unfollowed(f"{one.name} holds addresses of the pool")
            found = self._tree.names[path].get(one.name) if value and not listed else None
            starts = takes or one.name in words
            if starts and found is not None:
                name = identity(self._tree.world.graph.keys[found[0]])
                yield Event(STORE, self._paths.value(path, value[1:]), name)

    def _passed(self, name: str, key: str, place: int) -> Iterator[Event]:
        """What every call gives a parameter that starts the pool."""
        if key in self._tree.world.taken or plain(key) in self._tree.lost:
            raise Unfollowed(f"{key} starts the pool and is not only called")
        for caller, texts in self._tree.world.texts.items():
            for text in texts if plain(key) in self._words[caller] else ():
                for arguments in calls(text, plain(key)):
                    if place >= len(arguments) or self._declares(text, arguments[place]):
                        raise Unfollowed(f"{caller} starts the pool at a place that is not known")
                    yield Event(STORE, self._paths.value(min(self._tree.homes[caller]), arguments[place]), name)

    def _declares(self, text: list[str], argument: list[str]) -> bool:
        """True when a function declares one of these names itself."""
        opens = self._tree.world.types.starts_type
        names = {word for word in argument if word.isidentifier()}
        plain_ones = {word for before, word in pairwise(text) if opens(before)}
        pointers = {
            word for before, star, word in zip(text, text[1:], text[2:], strict=False) if star == "*" and opens(before)
        }
        return not names.isdisjoint(plain_ones | pointers)

    def changes(self, key: str, cursor: str) -> bool:
        """True when a call of a function may reach code that names the cursor."""
        seen = {key}
        pending = [key]
        while pending:
            one = pending.pop()
            words = self._words.get(one)
            if words is None:
                if plain(one) not in COPIES | FILLS:
                    return True
                continue
            if word_of(cursor) in words:
                return True
            fresh = {other for word in words & self._keys.keys() for other in self._keys[word]} - seen
            seen |= fresh
            pending += fresh
        return False

    def keeps(self, key: str, place: int) -> bool:
        """True when a function may keep an argument after it returns."""
        world = self._tree.world
        if plain(key) in COPIES | FILLS:
            return plain(key) in COPIES
        node = world.graph.find(PARAMETER, key, str(place))
        if key not in world.bodies or node is None:
            return True
        found = world.graph.reach([node])
        passed = {one for call in world.indirect for value in call.arguments for one in value.nodes}
        return not found.isdisjoint(passed) or any(self._is_kept(one) for one in found)

    def _is_kept(self, node: int) -> bool:
        """True for a place that outlives a call, and for an argument of code that is not read here."""
        key = self._tree.world.graph.keys[node]
        if key[0] != PARAMETER or key[1] in self._tree.world.bodies:
            return key[0] in _KEPT
        return plain(key[1]) not in FILLS

    def facts(self) -> Facts:
        """What is known of the symbols."""
        return self._facts

    def handed(self, key: str, trace: Trace, value: Sum) -> tuple[str, str]:
        """The cursor that a path moves over what it gives, and the parameter that holds the size."""
        signature = self._tree.world.signature(key)
        for place in range(len(signature.type.params) if signature else 0):
            size = parameter(key, place)
            if name := self.block(trace, value, symbol(size), {size}):
                return name, size
        return "", ""


class _Pool:
    """One try at a pool: the globals, parameters and arrays that hold an address of it."""

    def __init__(self, pools: Pools, cursor: str, names: frozenset[str]) -> None:
        self._pools = pools
        self._facts = pools.facts()
        self._cursor = cursor
        self._names = names
        self._traces = pools.traces(names)
        self._given = list(pools.starts(names))
        """What gives a global or a parameter of the pool its value outside every path."""
        stores = [one for traces in self._traces.values() for trace in traces for one in trace if one.kind == STORE]
        self._stores = stores + self._given

    def grown(self) -> frozenset[str]:
        """The names with those that they start from and those that take an address of the pool."""
        starts = {self._facts.address(one.value) for one in self._stores if one.name in self._names} - {""}
        if not starts <= self._names:
            return self._names | starts
        return self._names | {one.name for one in self._stores if self._weight(one.value) == 1}

    def check(self) -> frozenset[str]:
        """The globals of the pool. Raises `Unfollowed` when other code may know what the cursor gives."""
        others: set[str] = set()
        for key, traces in self._traces.items():
            for trace in traces:
                others |= self._check(key, trace)
        for one in self._given:
            if one.name == self._cursor:
                self._is_start(one)
        own = self._starts(self._cursor, frozenset())
        if not own:
            raise Unfollowed(f"no code starts the pool of {self._cursor}")
        for other in sorted(others - {self._cursor}):
            starts = self._starts(other, frozenset())
            if not starts or own & starts:
                raise Unfollowed(f"{other} may give the same bytes as {self._cursor}")
        return frozenset(word_of(name) for name in self._names - parameters(self._names) if "@" not in name)

    def _is_start(self, event: Event) -> bool:
        """True when a value starts the cursor over. Raises for one that is not known."""
        if event.value != Sum() and not self._facts.address(event.value):
            raise Unfollowed(f"{self._cursor} takes a value that is not known")
        return True

    def _check(self, key: str, trace: Trace) -> set[str]:
        """The other cursors that a path hands bytes of the pool out by. Raises when the path leaks an address."""
        given = next((one.value for one in trace if one.kind == GIVE), Sum())
        _, size = self._pools.handed(key, trace, given) if self._weight(given) else ("", "")
        others: set[str] = set()
        fresh = False
        for one in trace:
            if one.kind == STORE and one.name == self._cursor:
                fresh = self._moves(key, one, size) or fresh
            elif one.kind == CALL:
                fresh = fresh and not self._pools.changes(one.name, self._cursor)
            elif self._weight(one.value):
                others |= self._use(key, trace, one, size, fresh)
        return others

    def _weight(self, value: Sum) -> int:
        return self._facts.weight(value, self._names)

    def _moves(self, key: str, event: Event, size: str) -> bool:
        """True when a store starts the cursor over, and false when it moves it forward."""
        if self._facts.is_positive(event.value.plus(event.before, -1), {size}):
            return False
        if self._facts.holds(event.value, self._cursor):
            raise Unfollowed(f"{key} may move {self._cursor} back")
        return self._is_start(event)

    def _use(self, key: str, trace: Trace, event: Event, size: str, fresh: bool) -> set[str]:
        """The cursor that moves over the address that an event uses. `fresh` says that the pool was just started."""
        if self._is_harmless(event, fresh):
            return set()
        name = self._pools.handed(key, trace, event.value)[0] if event.kind == GIVE else ""
        if event.kind in (TOUCH, KEEP):
            name = self._pools.block(trace, event.value, event.before, {size})
        kept = event.kind == KEEP and name == self._cursor
        if kept or not name:
            raise Unfollowed(f"{key} uses an address of the pool of {self._cursor}")
        return {name}

    def _is_harmless(self, event: Event, fresh: bool) -> bool:
        """True when an address goes to another name of the pool, or is used where the pool has just started."""
        if event.kind == STORE:
            return self._weight(event.value) == 1 and not self._facts.holds(event.value, self._cursor)
        if event.kind == PASS and parameter(event.name, event.place) in self._names:
            return True
        if event.kind == PASS:
            return fresh and not self._pools.keeps(event.name, event.place)
        return event.kind == TOUCH and fresh

    def _starts(self, name: str, seen: frozenset[str]) -> set[Sum]:
        """Every value that a global or parameter starts at, down to the arrays that hold the pools."""
        out: set[Sum] = set()
        for one in self._stores:
            starts = one.name == name and name not in seen and bool(one.value.terms)
            if starts and not self._facts.holds(one.value, name):
                out |= self._down(one.value, seen | {name})
        return out

    def _down(self, value: Sum, seen: frozenset[str]) -> set[Sum]:
        plain = Sum(number=value.number)
        for name, count in value.terms:
            plain = plain.plus(Sum(((origin(name), count),)))
        for name, count in plain.terms:
            if name in self._names and count == 1 and (starts := self._starts(name, seen)):
                rest = plain.plus(symbol(name), -1)
                return {end for one in starts for end in self._down(one.plus(rest), seen | {name})}
        return {plain}


def split_objects(tree: Tree) -> tuple[dict[int, Given], dict[int, str]]:
    """Give each call of an allocator an object of its own. Any other call gives what every call of the function does.

    The first answer holds the new objects, and the second each other call with why its function is no allocator.
    """
    graph = tree.world.graph
    pools = Pools(tree)
    found: dict[int, Given] = {}
    shared: dict[int, str] = {}
    for node, made in list(graph.made.items()):
        try:
            found[node] = pools.judge(made)
        except Unfollowed as why:
            shared[node] = str(why)
            del graph.made[node]
            graph.flow(graph.node(RETURN, made.function), node)
    return found, shared
