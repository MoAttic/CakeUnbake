"""Whether any code of a tree can reach a range of bytes in a struct without naming a field of that range.

The question is asked for the struct itself and for every struct that holds it by value. Code reaches the range when a
pointer to the object is read as bytes, as a number or as another struct that has a field there, when it goes to code
that is not C here, or when a pointer to a field near the range steps into it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from cakeunbake.guard.cflow.graph import FIELD, Steps
from cakeunbake.guard.cflow.program import Program
from cakeunbake.guard.cflow.records import Place, Records, Span, beside
from cakeunbake.guard.cflow.types import FUNCTION, SCALARS, VOID, CType
from cakeunbake.guard.layout import BYTE_BITS, Field, Layouts, Unproven

_NO_RECORD = frozenset({VOID, FUNCTION, *SCALARS})


@dataclass
class Family:
    """The places that may hold a pointer to an object of a struct.

    `near` are those that a pointer to one flows to, and the places such a pointer comes from with all they flow to.
    `inside` are the same for a pointer that arithmetic made, so the object starts at an offset that is not known.
    """

    near: set[int] = field(default_factory=set)
    inside: set[int] = field(default_factory=set)


class Reach:
    """Answers for one tree. `reads` says whether any code names a field."""

    def __init__(self, program: Program, layouts: Layouts, reads: Callable[[str], bool]) -> None:
        self._graph = program.graph
        self._lost = program.lost
        self._records = Records(program.world.types, layouts)
        self._reads = reads
        self._pointers: dict[str, list[int]] = {}
        for node, kind in enumerate(self._graph.types):
            if _is_record(kind) and kind is not None:
                self._pointers.setdefault(kind.base, []).append(node)
        self._families: dict[str, Family] = {}
        self._forward: dict[int, set[int]] = {}
        self._join_twins()

    def refuse(self, record: str, slot: Field) -> None:
        """Raise `Unproven` when code can reach the bytes of this field of a struct."""
        name = self._records.core(record)
        start = slot.offset * BYTE_BITS + (slot.bit or 0)
        span = Span(start, start + (slot.width or slot.size * BYTE_BITS))
        self._refuse_in(name, [span])
        for outer, place in self._records.holding(name):
            self._refuse_in(outer, [span.moved(at) for at in place.elements()])

    # Pointers.

    def _join_twins(self) -> None:
        """Let two structs that the same object is read as share the pointers in them.

        A pointer that one struct type stores and another loads from the same bytes is one pointer.
        """
        joined: set[tuple[str, str]] = set()
        fresh = True
        while fresh:
            seen = {(one, other) for one in sorted(self._pointers) for other in self._views(one) if one < other}
            fresh = sum(self._join(*pair) for pair in sorted(seen - joined)) > 0
            joined |= seen
            if fresh:
                self._families.clear()
                self._forward.clear()

    def _views(self, record: str) -> set[str]:
        kinds = [self._graph.types[node] for node in self._family(record).near]
        return {kind.base for kind in kinds if kind is not None and _is_record(kind)}

    def _join(self, one: str, other: str) -> bool:
        grew = False
        for left, right in self._records.twins(one, other):
            first = self._graph.find(FIELD, left.owner, left.name)
            second = self._graph.find(FIELD, right.owner, right.name)
            if first is not None and second is not None and second not in self._graph.out[first]:
                self._graph.same(first, second)
                grew = True
        return grew

    def _family(self, record: str) -> Family:
        if record not in self._families:
            carved = self._graph.carved
            sources, made = self._before(self._pointers.get(record, []))
            inside: set[int] = set()
            while bases := {base for node in made for base in carved[node]} - inside:
                further, made = self._before(bases)
                inside |= further
            near = {node for one in sources for node in self._reached(one)}
            self._families[record] = Family(near, {node for one in inside for node in self._reached(one)})
        return self._families[record]

    def _reached(self, node: int) -> set[int]:
        if node not in self._forward:
            self._forward[node] = self._graph.reach(node)
        return self._forward[node]

    def _before(self, nodes: Iterable[int]) -> tuple[set[int], set[int]]:
        """Every place that these pointers may come from, and those among them that arithmetic made."""
        seen = set(nodes)
        pending = list(seen)
        while pending:
            fresh = self._graph.back[pending.pop()] - seen
            seen |= fresh
            pending += fresh
        return seen, seen & self._graph.carved.keys()

    def _where(self, node: int) -> str:
        return self._graph.where.get(node) or " ".join(p for p in self._graph.keys[node] if p not in "*&")

    # The struct as a whole.

    def _refuse_in(self, record: str, spans: list[Span]) -> None:
        self._refuse_lost(record)
        self._refuse_overlap(record, spans, f"{record} has ")
        family = self._family(record)
        for node in sorted(family.near):
            self._refuse_bytes(node, record)
            self._refuse_view(node, record, spans)
        for node in sorted(family.inside):
            kind = self._graph.types[node]
            if kind is not None and _is_record(kind) and kind.base != record:
                raise Unproven(f"{record} lies inside {kind.base} at an offset that is not known: {self._where(node)}")
        places = self._records.places(record)
        for place in places:
            self._refuse_steps(record, place, spans, places)

    def _refuse_lost(self, record: str) -> None:
        where = next((at for words, at in self._lost if record in words), None)
        if where is not None:
            raise Unproven(f"code that names {record} cannot be followed: {where}")

    def _refuse_bytes(self, node: int, record: str) -> None:
        """Refuse a pointer to the object that code reads as bytes or numbers, or that leaves the C of the tree."""
        graph = self._graph
        if node in graph.outside:
            raise Unproven(f"a pointer to {record} leaves the C code: {graph.outside[node]}")
        kind = graph.types[node]
        if _is_record(kind):
            return
        if node in graph.raw:
            raise Unproven(f"arithmetic on a pointer to {record} stands at {graph.raw[node]}")
        if kind is None or kind.is_carrier or not kind.points:
            return
        if kind.base != FUNCTION:
            raise Unproven(f"a byte cast of {record} stands at {self._where(node)}")

    def _refuse_view(self, node: int, record: str, spans: list[Span]) -> None:
        """Refuse another struct type that the same bytes are read as."""
        kind = self._graph.types[node]
        if kind is None or not _is_record(kind) or kind.base == record:
            return
        text = f"the second view {kind.base} at {self._where(node)} "
        steps = self._graph.steps.get(node, Steps())
        if steps.unknown or steps.low or steps.high:
            raise Unproven(text + f"steps over {record}")
        self._refuse_overlap(kind.base, spans, text + "has ")

    def _refuse_overlap(self, record: str, spans: list[Span], text: str) -> None:
        """Refuse a field that code names and that shares a bit with one of the ranges."""
        for place in self._records.places(record):
            met = not place.kind and any(span.meets(place.span) for span in spans)
            if met and self._reads(place.name):
                raise Unproven(f"{text}{place.name} over the same bytes")

    # Pointers to a field beside the range.

    def _refuse_steps(self, record: str, place: Place, spans: list[Span], places: tuple[Place, ...]) -> None:
        """Refuse a pointer to a field that steps out of it into a range."""
        start = self._graph.find("&", FIELD, place.owner, place.name)
        if start is None:
            return
        apart = [span for span in spans if not span.meets(place.span)]
        sides = {beside(place, span, places) for span in apart}
        name = f"{record}.{place.name}"
        for node in sorted(self._reached(start)) if apart else ():
            self._refuse_index(node, place, apart, sides)
            self._refuse_loose(node, place, sides, name)
            kind = self._graph.types[node]
            if kind is not None and _is_record(kind) and kind.base != place.kind:
                moved = [span.moved(-place.span.start) for span in apart]
                self._refuse_overlap(kind.base, moved, f"{name} is read as {kind.base}, which has ")

    def _refuse_index(self, node: int, place: Place, spans: list[Span], sides: set[int]) -> None:
        steps = self._graph.steps.get(node)
        if steps is None:
            return
        first, last = steps.low * place.stride, (steps.high + 1) * place.stride
        known = Span(place.span.start + first, place.span.start + last)
        ahead, behind = 1 in sides and steps.unknown, -1 in sides and steps.back
        if ahead or behind or any(span.meets(known) for span in spans):
            where = steps.unknown or self._where(node)
            raise Unproven(f"an index past {place.owner}.{place.name} reaches it at {where}")

    def _refuse_loose(self, node: int, place: Place, sides: set[int], name: str) -> None:
        graph = self._graph
        if node in graph.raw and place.stride > BYTE_BITS:
            raise Unproven(f"arithmetic on a pointer to {name} stands at {graph.raw[node]}")
        if node in graph.outside and 1 in sides:
            raise Unproven(f"a pointer to {name} beside it leaves the C code: {graph.outside[node]}")


def _is_record(kind: CType | None) -> bool:
    """True for a pointer to a struct."""
    if kind is None or kind.is_array:
        return False
    return len(kind.steps) == 1 and kind.base not in _NO_RECORD
