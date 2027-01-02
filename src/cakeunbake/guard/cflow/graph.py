"""Where pointers go in a tree of C code.

A node is a place that can hold a pointer: a variable, a parameter, a field of a struct type, what a function gives
back, or one cast. An edge says that the value of one place may be copied to another. A field is one node for every
object of its type, and the order of statements is not read, so the graph holds more copies than any run makes and
never fewer.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from cakeunbake.guard.cflow.types import BYTE, FLOAT, CType

Key = tuple[str, ...]
ADDRESS, _CONTENT = "&", "*"
GLOBAL, FIELD, PARAMETER, RETURN = "global", "field", "parameter", "return"
"""The kinds of named places."""
OBJECT = "object"
"""The kind of place that stands for what one call of an allocator gives."""
_DEEPEST = 2


@dataclass
class Steps:
    """How code steps from a pointer to its neighbours: the lowest and highest known step, and one that is not known."""

    low: int = 0
    high: int = 0
    unknown: str = ""
    back: str = ""

    def add(self, count: int | None, backwards: bool, at: str) -> None:
        """Keep one step. `count` is None when it is not a plain number."""
        if count is None:
            self.unknown = self.unknown or at
            if backwards:
                self.back = self.back or at
        else:
            self.low, self.high = min(self.low, count), max(self.high, count)


@dataclass(frozen=True)
class Front:
    """A table in front of a header: the places that hold the header, its struct, the table's struct and the count."""

    header: tuple[int, ...]
    kind: str
    table: str
    count: tuple[int, ...]
    at: str


@dataclass(frozen=True)
class Made:
    """A call of a function that may give a new object.

    `units` holds for each argument the struct that it is a whole number of, and `numbers` its value as a number.
    """

    function: str
    units: tuple[CType | None, ...]
    numbers: tuple[int | None, ...]
    at: str


@dataclass
class Graph:
    """The places of a tree and the copies between them."""

    keys: list[Key] = field(default_factory=list)
    types: list[CType | None] = field(default_factory=list)
    out: list[set[int]] = field(default_factory=list)
    back: list[set[int]] = field(default_factory=list)
    carved: dict[int, set[int]] = field(default_factory=dict)
    """A pointer made by arithmetic on the bytes of others: the new node with the nodes it came from."""
    steps: dict[int, Steps] = field(default_factory=dict)
    raw: dict[int, str] = field(default_factory=dict)
    """Where arithmetic is done on the number or the bytes of a pointer."""
    outside: dict[int, str] = field(default_factory=dict)
    """Places that code not read here may use, with what that code is."""
    fronts: dict[int, Front] = field(default_factory=dict)
    """A pointer to the table in front of a header. It holds no address of the header itself."""
    made: dict[int, Made] = field(default_factory=dict)
    """What each call of a function that may be an allocator gives."""
    loose: set[int] = field(default_factory=set)
    """Places that also take a value with no pointer in it, such as a plain number."""
    where: dict[int, str] = field(default_factory=dict)
    _ids: dict[Key, int] = field(default_factory=dict)

    def node(self, *key: str) -> int:
        """The node of a place."""
        found = self._ids.get(key)
        if found is None:
            found = self._ids[key] = len(self.keys)
            self.keys.append(key)
            self.types.append(None)
            self.out.append(set())
            self.back.append(set())
        return found

    def find(self, *key: str) -> int | None:
        """The node of a place, or None when no code met it."""
        return self._ids.get(key)

    def typed(self, node: int, kind: CType) -> int:
        """The node with the type its declaration gives it. An array is a place for its elements, not a pointer."""
        while kind.is_array and self.keys[node][0] != ADDRESS:
            kind = kind.target()
        if self.types[node] is None:
            self.types[node] = kind
        return node

    def flow(self, source: int, target: int) -> None:
        """The value of `source` may be copied to `target`. A byte and a float hold no pointer."""
        if source != target and self._may_hold(source) and self._may_hold(target):
            self.out[source].add(target)
            self.back[target].add(source)

    def _may_hold(self, node: int) -> bool:
        kind = self.types[node]
        return kind is None or kind.points or kind.base not in (BYTE, FLOAT)

    def same(self, one: int, other: int) -> None:
        """Two places that share their bytes."""
        self.flow(one, other)
        self.flow(other, one)

    def drop(self, nodes: Iterable[int]) -> None:
        """Nothing is copied to these places after all."""
        for node in nodes:
            for source in self.back[node]:
                self.out[source].discard(node)
            self.back[node] = set()

    def address(self, node: int) -> int:
        """The address of a place."""
        key = self.keys[node]
        if key[0] == _CONTENT:
            return self.node(*key[1:])
        found = self.node(ADDRESS, *key)
        kind = self.types[node]
        if kind is not None:
            self.typed(found, kind.decayed() if kind.is_array else kind.pointer())
        return found

    def content(self, node: int) -> int:
        """The place that a pointer held in this node points at."""
        key = self.keys[node]
        if key[0] == ADDRESS:
            return self.node(*key[1:])
        if key[:_DEEPEST] == (_CONTENT,) * _DEEPEST:
            return node
        found = self.node(_CONTENT, *key)
        kind = self.types[node]
        if kind is not None and kind.points:
            self.typed(found, kind.target())
        return found

    def step(self, nodes: Iterable[int], count: int | None, backwards: bool, at: str) -> None:
        """Code moves these pointers by whole elements."""
        for node in nodes:
            self.steps.setdefault(node, Steps()).add(count, backwards, at)

    def carve(self, nodes: tuple[int, ...], at: str) -> int:
        """Code does arithmetic on the bytes of these pointers. The result is a new place."""
        for node in nodes:
            self.raw.setdefault(node, at)
        made = self.node("carved", *(str(n) for n in nodes))
        self.carved.setdefault(made, set()).update(nodes)
        self.where.setdefault(made, at)
        return made

    def leaves(self, node: int, why: str) -> None:
        """Code that is not read here can use this place."""
        self.outside.setdefault(node, why)

    def settle(self) -> None:
        """Let pointers that may be equal share what they point at.

        What an argument of code that is not read here points at leaves with it. Two such arguments share nothing.
        """
        pending = deque(n for n in range(len(self.keys)) if self._has_content(n))
        done = {n for n in self.outside if self.keys[n][0] == PARAMETER}
        strangers = frozenset(done)
        while pending:
            node = pending.popleft()
            if node in done:
                continue
            done.add(node)
            held = self.content(node)
            near = self.out[node] | self.back[node]
            for other in near & strangers:
                self.leaves(held, self.outside[other])
            for other in near - strangers:
                if not self._stays_apart(other):
                    shared = self.content(other)
                    self.same(held, shared)
                    pending.append(other)
                    pending += [n for n in (held, shared) if self._has_content(n)]

    def reach(self, starts: Iterable[int]) -> set[int]:
        """Every node that the values of these may be copied to, with the nodes themselves."""
        return _closure(self.out, starts)

    def walk(self, starts: Iterable[int]) -> Iterator[int]:
        """The nodes of `reach`, one by one, those nearest to the starts first."""
        order = sorted(starts)
        seen = set(order)
        for node in order:
            yield node
            fresh = sorted(self.out[node] - seen)
            seen.update(fresh)
            order += fresh

    def sources(self, ends: Iterable[int]) -> set[int]:
        """Every node whose value may be copied to one of these, with the nodes themselves."""
        return _closure(self.back, ends)

    def masks(self, own: dict[int, int]) -> set[int]:
        """For the nodes together: each set of marks that the places one value flows to have, as the bits of a number.

        `own` gives the marks of a node. Nodes in a cycle hold the same values, so each cycle is worked out once.
        """
        done: dict[int, int] = {}
        for cycle in _cycles(self.out):
            inside = set(cycle)
            mask = 0
            for node in cycle:
                mask |= own.get(node, 0)
                for other in self.out[node] - inside:
                    mask |= done[other]
            done.update(dict.fromkeys(cycle, mask))
        return set(done.values())

    def _has_content(self, node: int) -> bool:
        key = self.keys[node]
        return key[0] == ADDRESS or (_CONTENT, *key) in self._ids

    def _stays_apart(self, node: int) -> bool:
        """True for a pointer to a record: what it holds is followed field by field."""
        kind = self.types[node]
        return kind is not None and kind.points and kind.target().is_record


def _closure(edges: list[set[int]], starts: Iterable[int]) -> set[int]:
    seen = set(starts)
    pending = list(seen)
    while pending:
        fresh = edges[pending.pop()] - seen
        seen |= fresh
        pending += fresh
    return seen


def _cycles(edges: list[set[int]]) -> list[list[int]]:
    """The strongly connected parts of a graph, each after every part it leads to (Kosaraju)."""
    back: list[list[int]] = [[] for _ in edges]
    for node, targets in enumerate(edges):
        for target in targets:
            back[target].append(node)
    seen: set[int] = set()
    return [_part(edges, root, seen) for root in reversed(_finished(back)) if root not in seen]


def _finished(edges: list[list[int]]) -> list[int]:
    """Every node, each after all that a walk from it finds first."""
    seen: set[int] = set()
    out: list[int] = []
    for root in range(len(edges)):
        path = [] if root in seen else [(root, iter(edges[root]))]
        seen.add(root)
        while path:
            node, rest = path[-1]
            other = next((n for n in rest if n not in seen), None)
            if other is None:
                out.append(node)
                path.pop()
            else:
                seen.add(other)
                path.append((other, iter(edges[other])))
    return out


def _part(edges: list[set[int]], root: int, seen: set[int]) -> list[int]:
    """The nodes that a walk from one finds outside those seen before."""
    part = [root]
    seen.add(root)
    for node in part:
        fresh = edges[node] - seen
        seen |= fresh
        part += fresh
    return part
