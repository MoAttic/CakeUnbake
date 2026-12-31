"""Whether any code of a tree can reach a range of bytes in a struct without naming a field of that range.

The question is asked for the struct itself and for every struct that holds it by value. Code reaches the range when a
pointer to the object is read as bytes, as a number or as another struct that has a field there, when it goes to code
that is not C here, or when a pointer to a field near the range steps into it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field

from cakeunbake.guard.cflow.graph import Steps
from cakeunbake.guard.cflow.program import Program
from cakeunbake.guard.cflow.types import INT, SCALARS, UNKNOWN, VOID, CType
from cakeunbake.guard.layout import Field, Layouts, Unproven

_MOST_ELEMENTS = 1024


@dataclass(frozen=True)
class Span:
    """A range of bytes from the start of a struct."""

    start: int
    stop: int

    def meets(self, start: int, stop: int) -> bool:
        """True when the two ranges share a byte."""
        return start < self.stop and self.start < stop


@dataclass(frozen=True)
class Place:
    """One field at its offset from the start of an outer struct, with the struct that declares it."""

    owner: str
    field: Field
    offset: int

    @property
    def stop(self) -> int:
        """The offset after its last byte."""
        return self.offset + self.field.size


@dataclass
class Family:
    """The places that may hold a pointer to an object of a struct.

    `held` are those that a pointer to one flows to. `origins` are the untyped places such a pointer comes from, with
    all they flow to. `inside` are the same for a pointer that arithmetic made, so the object starts at an offset that
    is not known.
    """

    held: set[int] = field(default_factory=set)
    origins: set[int] = field(default_factory=set)
    inside: set[int] = field(default_factory=set)


class Reach:
    """Answers for one tree. `reads` says whether any code names a field."""

    def __init__(self, program: Program, layouts: Layouts, reads: Callable[[str], bool]) -> None:
        self._graph = program.graph
        self._types = program.world.types
        self._lost = program.lost
        self._layouts = layouts
        self._reads = reads
        self._pointers: dict[str, list[int]] = {}
        self._addresses: dict[str, list[tuple[str, int]]] = {}
        for node, kind in enumerate(self._graph.types):
            if kind is not None and len(kind.steps) == 1 and not kind.is_array:
                self._pointers.setdefault(kind.base, []).append(node)
        self._families: dict[str, Family] = {}
        self._forward: dict[int, set[int]] = {}
        self._holders: dict[str, list[tuple[str, Place]]] | None = None

    def refuse(self, record: str, slot: Field) -> None:
        """Raise `Unproven` when code can reach the bytes of this field of a struct."""
        name = self._core(record)
        self._refuse_lost(name)
        spans = [Span(slot.offset, slot.offset + slot.size)]
        self._refuse_in(name, spans, slot.name)
        for outer, place in self._holding(name):
            self._refuse_lost(outer)
            self._refuse_in(outer, self._repeated(place, spans[0]), slot.name)

    # The structs around a struct.

    def _core(self, name: str) -> str:
        return self._types.named(name).base

    def _holding(self, name: str) -> list[tuple[str, Place]]:
        """Every struct that holds one of these by value, at any depth, with where."""
        if self._holders is None:
            self._holders = {}
            for outer in self._layouts.holders():
                if self._core(outer) != outer:
                    continue
                for place in self._places(outer):
                    if place.field.kind:
                        self._holders.setdefault(self._core(place.field.kind), []).append((outer, place))
        for outer, record in self._types.records.items():
            inner = [kind for _, kind in record.fields.values() if kind.base == name and "*" not in kind.steps]
            if inner and not self._known(outer):
                raise Unproven(f"{outer} holds the struct and its layout is not known")
        return self._holders.get(name, [])

    def _known(self, record: str) -> bool:
        try:
            self._layouts.shape(record.partition(".")[0])
        except Unproven:
            return False
        return True

    def _places(self, record: str) -> list[Place]:
        """Every field of a struct, down through the structs it holds by value. An unknown layout has none."""
        try:
            fields = self._layouts.shape(record).fields
        except Unproven:
            return []
        return list(self._down(record, fields, 0))

    def _down(self, owner: str, fields: Iterable[Field], offset: int) -> Iterator[Place]:
        for one in fields:
            yield Place(owner, one, offset + one.offset)
            if one.parts:
                yield from self._down(one.kind or owner, one.parts, offset + one.offset)

    @staticmethod
    def _repeated(place: Place, slot: Span) -> list[Span]:
        """The bytes of a slot in each element of the field that holds its struct."""
        stride = place.field.stride or place.field.size
        count = place.field.size // stride if stride else 0
        if count > _MOST_ELEMENTS:
            raise Unproven(f"{place.owner}.{place.field.name} holds more of the struct than this can follow")
        starts = [place.offset + n * stride for n in range(count)]
        return [Span(at + slot.start, at + slot.stop) for at in starts]

    # One struct.

    def _refuse_in(self, record: str, spans: list[Span], slot: str) -> None:
        places = self._places(record)
        self._refuse_overlap(record, spans, f"{record}.", skip=slot)
        family = self._family(record)
        for node in sorted(family.held | family.origins):
            self._refuse_bytes(node, record)
        for node in sorted(family.held | family.origins):
            self._refuse_view(node, record, spans, exact=True)
        for node in sorted(family.inside):
            self._refuse_view(node, record, spans, exact=False)
        for place in places:
            for span in spans:
                self._refuse_steps(record, place, span, places)

    def _family(self, record: str) -> Family:
        if record not in self._families:
            graph = self._graph
            starts = self._pointers.get(record, [])
            found = Family()
            for node in starts:
                found.held |= self._reached(node)
            before, made = self._before(starts)
            for node in before - found.held:
                found.origins |= self._reached(node)
            inside, more = self._before([base for node in made for base in graph.carved[node]])
            while more:
                further, more = self._before([b for node in more for b in graph.carved[node] if b not in inside])
                inside |= further
            for node in inside:
                found.inside |= self._reached(node)
            self._families[record] = found
        return self._families[record]

    def _reached(self, node: int) -> set[int]:
        if node not in self._forward:
            self._forward[node] = self._graph.reach(node)
        return self._forward[node]

    def _before(self, nodes: Iterable[int]) -> tuple[set[int], set[int]]:
        """Every place that these pointers may come from, and those among them that arithmetic made."""
        graph = self._graph
        seen = set(nodes)
        pending = list(seen)
        while pending:
            fresh = graph.back[pending.pop()] - seen
            seen |= fresh
            pending += fresh
        return seen, seen & graph.carved.keys()

    def _where(self, node: int) -> str:
        where = self._graph.where.get(node)
        return where or " ".join(p for p in self._graph.keys[node] if p not in "*&")

    def _refuse_bytes(self, node: int, record: str) -> None:
        """Refuse a pointer to the object that code reads as bytes or numbers, or that leaves the C of the tree."""
        graph = self._graph
        if node in graph.outside:
            raise Unproven(f"a pointer to {record} leaves the C code: {graph.outside[node]}")
        kind = graph.types[node]
        if node in graph.raw and (kind is None or not self._is_record(kind)):
            raise Unproven(f"arithmetic on a pointer to {record} stands at {graph.raw[node]}")
        if kind is None or not kind.points or self._is_record(kind) or kind.base == "function":
            return
        if kind.base in SCALARS or len(kind.steps) > 1:
            raise Unproven(f"a byte cast of {record} stands at {self._where(node)}")

    @staticmethod
    def _is_record(kind: CType) -> bool:
        return len(kind.steps) == 1 and kind.base not in (VOID, INT, UNKNOWN, *SCALARS)

    def _refuse_view(self, node: int, record: str, spans: list[Span], exact: bool) -> None:
        """Refuse another struct type that the same bytes are read as."""
        kind = self._graph.types[node]
        if kind is None or not self._is_record(kind) or kind.base in (record, "function"):
            return
        text = f"the second view {kind.base} at {self._where(node)} "
        if not exact:
            raise Unproven(text + f"holds {record} at an offset that is not known")
        steps = self._graph.steps.get(node, Steps())
        if steps.unknown or steps.low or steps.high:
            raise Unproven(text + f"steps over {record}")
        self._refuse_overlap(kind.base, spans, text + "has ")

    def _refuse_overlap(self, record: str, spans: list[Span], text: str, skip: str = "") -> None:
        """Refuse a field that code names and that shares a byte with one of the ranges."""
        try:
            fields = self._layouts.shape(record).fields
        except Unproven as why:
            raise Unproven(f"{text}no known layout: {why}") from why
        for place in self._down(record, fields, 0):
            if place.field.parts or place.field.name == skip or not self._reads(place.field.name):
                continue
            for span in spans:
                if span.meets(place.offset, place.stop):
                    raise Unproven(f"{text}{place.field.name} over the same bytes")

    # Pointers to a field beside the range.

    def _refuse_steps(self, record: str, place: Place, slot: Span, places: list[Place]) -> None:
        """Refuse a pointer to a field that steps out of it into the range."""
        graph = self._graph
        start = graph.find("&", "field", self._core(place.owner), place.field.name)
        if start is None or slot.meets(place.offset, place.stop):
            return
        beside = _beside(place, slot, places)
        stride = place.field.stride or place.field.size
        name = f"{record}.{place.field.name}"
        for node in sorted(self._reached(start)):
            steps = graph.steps.get(node)
            if steps is not None:
                low, high = place.offset + steps.low * stride, place.offset + (steps.high + 1) * stride
                if slot.meets(low, high) or (beside > 0 and steps.unknown) or (beside < 0 and steps.back):
                    raise Unproven(f"an index past {name} reaches it at {steps.unknown or self._where(node)}")
            if node in graph.raw and stride > 1:
                raise Unproven(f"arithmetic on a pointer to {name} stands at {graph.raw[node]}")
            if node in graph.outside and beside > 0:
                raise Unproven(f"a pointer to {name} beside it leaves the C code: {graph.outside[node]}")
            self._refuse_wide(node, place, slot, name)

    def _refuse_wide(self, node: int, place: Place, slot: Span, name: str) -> None:
        """Refuse a pointer to a field that is read as a bigger struct which covers the range."""
        kind = self._graph.types[node]
        if kind is None or not self._is_record(kind) or kind.base == self._core(place.field.kind or ""):
            return
        self._refuse_overlap(
            kind.base,
            [Span(slot.start - place.offset, slot.stop - place.offset)],
            f"{name} is read as {kind.base} with ",
        )

    def _refuse_lost(self, record: str) -> None:
        for words, where in self._lost:
            if record in words:
                raise Unproven(f"code that names {record} cannot be followed: {where}")


def _beside(place: Place, slot: Span, places: list[Place]) -> int:
    """1 when no field stands between this one and the range after it, -1 for the range before it, or 0."""
    if place.stop <= slot.start:
        between = any(place.stop <= one.offset and one.stop <= slot.start for one in places)
        return 0 if between else 1
    between = any(slot.stop <= one.offset and one.stop <= place.offset for one in places)
    return 0 if between else -1
