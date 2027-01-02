"""Where each field of a struct lies in it and in every struct that holds it by value, in bits."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

from cakeunbake.guard.cflow.types import UNNAMED, TypeTable
from cakeunbake.guard.editions import PLAIN, Absent, Build, Unproven
from cakeunbake.guard.layout import BYTE_BITS, Field, Layouts, Shape

_MOST_ELEMENTS = 1024


@dataclass(frozen=True)
class Span:
    """A range of bits from the start of a struct."""

    start: int
    stop: int

    def meets(self, other: Span) -> bool:
        """True when the two ranges share a bit."""
        return other.start < self.stop and self.start < other.stop

    def moved(self, by: int) -> Span:
        """The range as far from another start."""
        return Span(self.start + by, self.stop + by)


@dataclass(frozen=True)
class Place:
    """One field where it lies in an outer struct. `owner` is the struct that declares it, `kind` the one it holds."""

    owner: str
    name: str
    kind: str
    span: Span
    stride: int
    single: bool

    def elements(self) -> list[int]:
        """Where each element of the field starts."""
        count = (self.span.stop - self.span.start) // self.stride if self.stride else 0
        if count > _MOST_ELEMENTS:
            raise Unproven(f"{self.owner}.{self.name} holds more of the struct than this can follow")
        return [self.span.start + n * self.stride for n in range(count)]


class Records:
    """The places of the fields of every struct of a tree."""

    def __init__(self, types: TypeTable, layouts: Layouts) -> None:
        self._types = types
        self._layouts = layouts
        self._places: dict[tuple[str, Build], tuple[Place, ...] | str] = {}
        self._holders: dict[str, list[str]] | None = None
        self._build = PLAIN

    def core(self, name: str) -> str:
        """The one name of a struct, whichever of its names this is."""
        return self._types.named(name).base

    def each[T](self, read: Callable[[], T]) -> list[T]:
        """What `read` gives in each edition that the layouts it asks for tell apart."""

        def judge(build: Build) -> T:
            outer, self._build = self._build, build
            try:
                return read()
            finally:
                self._build = outer

        return list(self._layouts.each(judge).values())

    def shape(self, record: str) -> Shape:
        """The layout of a struct in the edition that is read."""
        return self._layouts.shape(record, self._build)

    def places(self, record: str) -> tuple[Place, ...]:
        """Every field of a struct, down through the structs it holds by value. An edition without it has none."""
        key = (record, self._build)
        try:
            fields = self.shape(record).fields
            if key not in self._places:
                self._places[key] = tuple(self._down(record, fields, 0))
        except Absent:
            return ()
        except Unproven as why:
            self._places[key] = str(why)
        found = self._places[key]
        if isinstance(found, str):
            raise Unproven(f"the layout of {record} is not known: {found}")
        return found

    def _down(self, record: str, fields: Iterable[Field], at: int) -> Iterator[Place]:
        if record in self._types.unsure:
            raise Unproven(f"{self._types.unsure[record] or 'its body'} has two types in the editions")
        for one in fields:
            declared = self._types.member(record, one.name)
            if declared is None:
                raise Unproven(f"{one.name} cannot be found in {record}")
            owner, kind = declared
            start = at + one.offset * BYTE_BITS + (one.bit or 0)
            size = one.width or one.size * BYTE_BITS
            stride = one.stride * BYTE_BITS or size
            inner = kind.base if one.parts else ""
            yield Place(owner, one.name, inner, Span(start, start + size), stride, not one.stride)
            yield from self._down(inner, one.parts, start) if one.parts else ()

    def holding(self, name: str) -> Iterator[tuple[str, Place]]:
        """Every struct that holds one of these by value, at any depth, with where. One not known refuses."""
        if self._holders is None:
            self._holders = {}
            unnamed = {one for one in self._types.records if one.startswith(UNNAMED) and "." not in one[len(UNNAMED) :]}
            for outer in sorted(unnamed | {self.core(one) for one in self._layouts.holders()}):
                for kind in self._held(outer, set()):
                    self._holders.setdefault(kind, []).append(outer)
        for outer in self._holders.get(name, []):
            yield from ((outer, place) for place in self.places(outer) if place.kind == name)

    def _held(self, outer: str, seen: set[str]) -> set[str]:
        record = self._types.records.get(outer)
        for _, kind in record.fields.values() if record else ():
            if kind.base in self._types.records and "*" not in kind.steps and kind.base not in seen:
                seen.add(kind.base)
                self._held(kind.base, seen)
        return seen

    def known(self, record: str) -> tuple[Place, ...]:
        """The places of a struct in every edition, or none when its layout is not known.

        No range of a struct with no known layout is ever proven.
        """
        try:
            return tuple(dict.fromkeys(place for places in self.each(lambda: self.places(record)) for place in places))
        except Unproven:
            return ()


def beside(place: Place, slot: Span, places: Iterable[Place]) -> int:
    """1 when no field stands between this one and the range after it, -1 for the range before it, or 0."""
    if place.span.stop <= slot.start:
        gap, side = Span(place.span.stop, slot.start), 1
    else:
        gap, side = Span(slot.stop, place.span.start), -1
    between = any(gap.start <= one.span.start and one.span.stop <= gap.stop for one in places)
    return 0 if between else side
