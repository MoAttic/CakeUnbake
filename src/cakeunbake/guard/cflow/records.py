"""Where each field of a struct lies in it and in every struct that holds it by value, in bits."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from cakeunbake.guard.cflow.types import UNNAMED, TypeTable
from cakeunbake.guard.layout import BYTE_BITS, Field, Layouts, Unproven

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
        self._places: dict[str, tuple[Place, ...] | str] = {}
        self._holders: dict[str, list[tuple[str, Place]]] | None = None

    def core(self, name: str) -> str:
        """The one name of a struct, whichever of its names this is."""
        return self._types.named(name).base

    def places(self, record: str) -> tuple[Place, ...]:
        """Every field of a struct, down through the structs it holds by value."""
        if record not in self._places:
            try:
                self._places[record] = tuple(self._down(record, self._layouts.shape(record).fields, 0))
            except Unproven as why:
                self._places[record] = str(why)
        found = self._places[record]
        if isinstance(found, str):
            raise Unproven(f"the layout of {record} is not known: {found}")
        return found

    def _down(self, record: str, fields: Iterable[Field], at: int) -> Iterator[Place]:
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

    def holding(self, name: str) -> list[tuple[str, Place]]:
        """Every struct that holds one of these by value, at any depth, with where."""
        if self._holders is None:
            self._holders = {}
            for outer in {self.core(one) for one in self._layouts.holders()}:
                self._hold(outer)
            for outer in [
                one for one in self._types.records if one.startswith(UNNAMED) and "." not in one[len(UNNAMED) :]
            ]:
                for kind in self._held(outer, set()):
                    self._holders.setdefault(kind, []).append(
                        (outer, Place(outer, "", kind, Span(0, 0), 0, single=True))
                    )
        found = self._holders.get(name, [])
        for outer in {one for one, _ in found}:
            self.places(outer)
        return found

    def _hold(self, outer: str) -> None:
        """Keep what a struct holds. One whose layout is not known still counts, so that it refuses."""
        holders = self._holders if self._holders is not None else {}
        try:
            for place in self.places(outer):
                if place.kind:
                    holders.setdefault(place.kind, []).append((outer, place))
        except Unproven:
            for kind in self._held(outer, set()):
                holders.setdefault(kind, []).append((outer, Place(outer, "", kind, Span(0, 0), 0, single=True)))

    def _held(self, outer: str, seen: set[str]) -> set[str]:
        record = self._types.records.get(outer)
        for _, kind in record.fields.values() if record else ():
            if kind.base in self._types.records and "*" not in kind.steps and kind.base not in seen:
                seen.add(kind.base)
                self._held(kind.base, seen)
        return seen

    def known(self, record: str) -> tuple[Place, ...]:
        """The places of a struct, or none when its layout is not known. No range of such a struct is ever proven."""
        try:
            return self.places(record)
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
