"""Values that are not known, written as sums of symbols, and what one path through a function does with them."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

STORE, TOUCH, KEEP, PASS, CALL, GIVE = "store", "touch", "keep", "pass", "call", "give"
"""What a path does: set a global, use memory, put a value in memory, pass a value, call a function, return a value."""
_EPOCH = "'"
_UNKNOWN = "?"


@dataclass(frozen=True)
class Sum:
    """A number plus symbols, each so many times."""

    terms: tuple[tuple[str, int], ...] = ()
    number: int = 0

    def plus(self, other: Sum, times: int = 1) -> Sum:
        """This and the other so many times."""
        known = dict(self.terms)
        for name, count in other.terms:
            known[name] = known.get(name, 0) + count * times
        terms = tuple(sorted((name, count) for name, count in known.items() if count))
        return Sum(terms, self.number + other.number * times)

    def scaled(self, times: int) -> Sum:
        """This so many times."""
        return Sum().plus(self, times)


ZERO = Sum()


def symbol(name: str) -> Sum:
    """One symbol."""
    return Sum(((name, 1),))


def later(name: str, epoch: int) -> Sum:
    """What a global holds after a call, which may have changed it."""
    return symbol(f"{name}{_EPOCH}{epoch}" if epoch else name)


def origin(name: str) -> str:
    """The global, parameter or array that a symbol stands for, whenever it was read."""
    return name.partition(_EPOCH)[0]


@dataclass(frozen=True)
class Event:
    """One thing that a path does. `name` is the global or the function, and `place` the number of an argument.

    `before` is what a global held before a store, or the size of the memory that is used.
    """

    kind: str
    value: Sum = ZERO
    name: str = ""
    before: Sum = ZERO
    place: int = 0


Trace = list[Event]


@dataclass
class Facts:
    """What is known of the symbols of a tree."""

    bounds: dict[str, tuple[int | None, int | None]] = field(default_factory=dict)
    made_from: dict[str, tuple[Sum, ...]] = field(default_factory=dict)
    """The values that went into a result that this does not work out."""
    pointers: set[str] = field(default_factory=set)
    """The symbols that hold an address by their type."""
    _count: int = 0

    def fresh(self) -> int:
        """A new number."""
        self._count += 1
        return self._count

    def unknown(self, *sources: Sum, low: int | None = None, high: int | None = None) -> Sum:
        """A result that is not worked out, with the values that went into it."""
        name = f"{_UNKNOWN}{self.fresh()}"
        self.bounds[name] = (low, high)
        self.made_from[name] = tuple(one for one in sources if one.terms)
        return symbol(name)

    def is_positive(self, value: Sum, sizes: Iterable[str] = ()) -> bool:
        """True when a value is surely zero or more. The symbols of `sizes` are sizes, which are never below zero."""
        least = value.number
        for name, count in value.terms:
            low, high = (0, None) if name in sizes else self.bounds.get(name, (None, None))
            edge = low if count > 0 else high
            if edge is None:
                return False
            least += count * edge
        return least >= 0

    def holds(self, value: Sum, name: str) -> bool:
        """True when a global or parameter went into a value."""
        return any(
            origin(one) == name or any(self.holds(source, name) for source in self.made_from.get(one, ()))
            for one, _ in value.terms
        )

    def weight(self, value: Sum, pool: frozenset[str]) -> int:
        """How many addresses of a pool a value adds up. The distance between two is a plain number, and weighs 0."""
        total = 0
        for name, count in value.terms:
            mixed = any(self.weight(source, pool) for source in self.made_from.get(name, ()))
            total += count if mixed or origin(name) in pool else 0
        return total

    def address(self, value: Sum) -> str:
        """The one symbol of a sum that is an address, or an empty string when that is not sure."""
        names = [name for name, _ in value.terms]
        if len(names) > 1:
            names = [name for name in names if origin(name) in self.pointers]
        sure = len(names) == 1 and not names[0].startswith(_UNKNOWN) and dict(value.terms)[names[0]] == 1
        return origin(names[0]) if sure else ""
