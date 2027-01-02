"""Writes down what one step of an expression does to a pointer: a copy, a cast, arithmetic or a read through it."""

from __future__ import annotations

from cakeunbake.guard.cflow.graph import FIELD, Front
from cakeunbake.guard.cflow.tokens import Unfollowed
from cakeunbake.guard.cflow.types import BYTE, FLOAT, FUNCTION, NOTHING, POINTER, UNKNOWN, VOID, CType, TypeReader
from cakeunbake.guard.cflow.world import Scope, Value, World

_MOST_SHIFT = 32


class Places:
    """The steps that the code of one scope takes."""

    def __init__(self, world: World, scope: Scope) -> None:
        self.world = world
        self.graph = world.graph
        self.scope = scope
        self.reader = TypeReader(world.types)
        self._casts = 0

    def count(self) -> str:
        """A new number for a place that has no name."""
        self._casts += 1
        return str(self._casts)

    # Copies.

    def store(self, value: Value, target: int, kind: CType) -> None:
        """Copy a value to a place of this type."""
        if value.type.is_record:
            return
        if not value.nodes or CType(FLOAT) in (kind, value.type):
            self.graph.loose.add(target)
            return
        for node in value.nodes:
            self.graph.flow(node, target)

    def assign(self, target: Value, value: Value) -> None:
        """Copy a value to every place that the left side of an assignment may be."""
        for place in target.places:
            self.store(value, place, target.type)

    def temporary(self, value: Value, kind: CType) -> Value:
        """The value seen as another type."""
        if kind.points and value.number and not value.nodes:
            fixed = self.graph.typed(self.graph.node("cast", self.scope.name, self.count()), kind)
            self.graph.leaves(fixed, f"the fixed address 0x{value.number:X} at {self.scope.at}")
            return Value(kind, (fixed,))
        if not value.nodes or kind == CType(FLOAT):
            return Value(kind, number=value.number, function=value.function)
        made = self.graph.typed(self.graph.node("cast", self.scope.name, self.count()), kind)
        self.graph.where[made] = self.scope.at
        for node in value.nodes:
            self.graph.flow(node, made)
        return Value(kind, (made,), function=value.function, before=value)

    def compare(self, *values: Value) -> None:
        """Code only compares these values, so a cast made for it reads nothing."""
        for value in values:
            if value.before is not None:
                self.graph.drop(value.nodes)

    # Arithmetic.

    def arithmetic(self, left: Value, right: Value, operator: str) -> Value:
        """The result of `left operator right`, with the step it makes on a pointer."""
        if left.type.points and right.type.points:
            return Value(NOTHING)
        if right.type.points:
            left, right = right, left
        front = self._front(left, right) if operator == "-" else None
        if front is not None:
            return front
        if left.type.points and not _is_raw(left.type):
            count = right.number
            if count is not None and operator == "-":
                count = -count
            self.graph.step(left.nodes, count, operator == "-", self.scope.at)
            return Value(left.type.decayed(), left.nodes)
        return self._worked(left, right, operator)

    def _worked(self, left: Value, right: Value, operator: str) -> Value:
        """What arithmetic makes of two numbers, or of the number or the bytes of a pointer."""
        nodes = tuple(sorted({*left.nodes, *right.nodes}))
        if CType(FLOAT) in (left.type, right.type):
            return Value(CType(FLOAT))
        kind = left.type.decayed() if left.type.points else NOTHING
        units = (left.size_of, left.holds, right.size_of, right.holds) if operator == "*" else ()
        holds = next((one for one in units if one is not None), None)
        if not nodes:
            return Value(kind, number=_fold(left.number, right.number, operator), holds=holds)
        self.graph.step(nodes, None, True, self.scope.at)
        return Value(kind, (self.graph.carve(nodes, self.scope.at),), holds=holds)

    def _front(self, left: Value, right: Value) -> Value | None:
        """The table in front of a header, for a pointer to the header that was only cast to step back from it."""
        header = left.before
        if header is None or right.type.points or left.type.base == header.type.base:
            return None
        back = bool(right.nodes) or (right.number or 0) > 0
        if not (back and _to_record(left.type) and _to_record(header.type)):
            return None
        self.graph.drop(left.nodes)
        made = self.graph.typed(self.graph.node("front", self.scope.name, self.count()), left.type)
        self.graph.fronts[made] = Front(header.nodes, header.type.base, left.type.base, right.nodes, self.scope.at)
        self.graph.where[made] = self.scope.at
        return Value(left.type, (made,))

    def address(self, value: Value) -> Value:
        """What `&` gives."""
        if value.function:
            return value
        if value.type.is_record and not value.places:
            return Value(value.type.pointer(), value.nodes)
        return Value(value.type.pointer(), tuple(self.graph.address(n) for n in value.places))

    def bump(self, value: Value, word: str) -> Value:
        """What `++` or `--` does."""
        self.assign(value, self.arithmetic(value, Value(NOTHING), word[0]))
        return Value(value.type, value.nodes, value.places)

    # Places.

    def place(self, node: int, kind: CType) -> Value:
        """The value of a named place. An array or a struct stands for its address."""
        if kind.is_array or kind.is_record:
            return Value(kind, (self.graph.address(node),), (node,))
        return Value(kind, (node,), (node,))

    def pointed(self, value: Value) -> Value:
        """What a pointer points at."""
        if value.type.base == FUNCTION and len(value.type.steps) <= 1:
            return value
        if not value.type.points:
            raise Unfollowed("a number is read through")
        kind = value.type.target()
        if kind.is_record:
            return Value(kind, value.nodes)
        places = tuple(self.graph.content(n) for n in value.nodes)
        if kind.is_array:
            return Value(kind, value.nodes, places)
        return Value(kind, places, places)

    def member(self, value: Value, name: str) -> Value:
        """The field of a struct or of what a pointer to one holds."""
        found = self.world.types.member(value.type.base, name)
        if found is None:
            raise Unfollowed(f"{value.type.base} has no field {name}")
        owner, kind = found
        return self.place(self.graph.typed(self.graph.node(FIELD, owner, name), kind), kind)


def _to_record(kind: CType) -> bool:
    """True for a pointer to one struct."""
    return kind.steps == (POINTER,) and kind.target().is_record


def _is_raw(kind: CType) -> bool:
    """True for a pointer whose steps are bytes."""
    return kind.steps == (POINTER,) and kind.base in (VOID, BYTE, UNKNOWN)


def _fold(left: int | None, right: int | None, operator: str) -> int | None:
    if left is None or right is None:
        return None
    results = {"+": left + right, "-": left - right, "*": left * right, "|": left | right, "&": left & right}
    if operator in ("<<", ">>") and 0 <= right < _MOST_SHIFT:
        return left << right if operator == "<<" else left >> right
    return results.get(operator)
