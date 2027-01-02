"""Whether any code of a tree can reach a range of bytes in a struct without naming a field of that range.

The question is asked for the struct itself and for every struct that holds it by value. Code reaches the range when a
pointer to the object is read as bytes, as a number or as another struct that has a field there, when it goes to code
that is not C here, or when a pointer to a field near the range steps into it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from cakeunbake.guard.cflow.graph import FIELD, GLOBAL, PARAMETER, RETURN, Steps
from cakeunbake.guard.cflow.program import Program
from cakeunbake.guard.cflow.records import Place, Records, Span, beside
from cakeunbake.guard.cflow.types import FUNCTION, SCALARS, VOID, CType
from cakeunbake.guard.layout import BYTE_BITS, POINTER, Field, Layouts, Unproven

_GIVEN = frozenset({GLOBAL, FIELD, PARAMETER, RETURN})
_NO_RECORD = frozenset({VOID, FUNCTION, *SCALARS})


@dataclass
class Family:
    """What the places that may hold a pointer to an object of a struct say of it.

    Those are the places that a pointer to one flows to, and the places such a pointer comes from with all they flow
    to. `refusal` is why no range of the struct can be proven, or an empty string. `views` is each other struct type
    the object is read as, with one place that does so.
    """

    refusal: str = ""
    views: dict[str, int] = field(default_factory=dict)


class Reach:
    """Answers for one tree.

    `reads` says whether any code names a field, and `stranger` what reaches a global object by its address alone.
    """

    def __init__(
        self, program: Program, layouts: Layouts, reads: Callable[[str], bool], stranger: Callable[[str], str]
    ) -> None:
        self._world = program.world
        self._stranger = stranger
        self._graph = program.graph
        self._lost = program.lost
        self._records = Records(program.world.types, layouts)
        self._reads = reads
        self._pointers: dict[str, list[int]] = {}
        for node, kind in enumerate(self._graph.types):
            if _is_record(kind) and kind is not None:
                self._pointers.setdefault(kind.base, []).append(node)
        self._families: dict[str, Family] = {}
        self._join_twins()
        self._unentered, self._hollow = self._never_given(program.dead)

    def _never_given(self, dead: frozenset[str]) -> tuple[set[int], set[int]]:
        """The parameters of the dead functions, and the places that get a value from nothing but those."""
        graph = self._graph
        unentered = {n for n, key in enumerate(graph.keys) if key[0] == PARAMETER and key[1] in dead}
        roots = (n for n in range(len(graph.keys)) if not graph.back[n] and n not in unentered)
        return unentered, graph.reach(unentered) - graph.reach(roots)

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
        names = sorted(self._pointers)
        own = {node: 1 << bit for bit, name in enumerate(names) for node in self._pointers[name]}
        joined: set[int] = set()
        fresh = 1
        while fresh:
            masks = {mask for mask in self._graph.masks(own) if mask & (mask - 1)} - joined
            joined |= masks
            fresh = sum(self._join([n for bit, n in enumerate(names) if mask >> bit & 1]) for mask in sorted(masks))

    def _join(self, records: list[str]) -> int:
        """Join the pointers at the same bit of structs that one object is read as, and count the new joints."""
        found: dict[int, list[int]] = {}
        for record in records:
            for place in self._records.known(record):
                node = self._graph.find(FIELD, place.owner, place.name)
                if node is not None and not place.kind and place.stride == POINTER * BYTE_BITS:
                    found.setdefault(place.span.start, []).append(node)
        return sum(self._join_all(nodes) for nodes in found.values())

    def _join_all(self, nodes: list[int]) -> int:
        """Join fields that share their bytes. Where none of them is a pointer, a number stays a number."""
        graph = self._graph
        kinds = {node: graph.types[node] for node in nodes}
        first = next((node for node, kind in kinds.items() if kind is not None and kind.points), None)
        if first is None:
            return 0
        fresh = [node for node in nodes if node != first and first not in graph.out[node]]
        for node in fresh:
            graph.same(node, first)
        return sum(first in graph.out[node] for node in fresh)

    def _family(self, record: str) -> Family:
        """What every place that may hold a pointer to the struct says of it.

        A refusal names what the pointers of the struct itself flow to before anything that only shares a place.
        """
        if record not in self._families:
            own = self._pointers.get(record, [])
            sources = self._graph.sources(own)
            found = self._families[record] = Family()
            found.refusal = self._tried(record, own, found) or self._unknown(record, sources)
            if not found.refusal and (shared := self._tried(record, sources, found)):
                found.refusal = f"{shared}, through a place that other objects share"
            found.refusal = found.refusal or self._around(record, sources)
        return self._families[record]

    def _tried(self, record: str, starts: Iterable[int], family: Family) -> str:
        """The first refusal among the places that these pointers flow to."""
        tried = (self._bytes(n, record) or self._view(n, record, family) for n in self._graph.walk(starts))
        return next((why for why in tried if why), "")

    def _unknown(self, record: str, sources: set[int]) -> str:
        """Why it is not known what a pointer to the object holds: no code gives one of its sources a value.

        Something sets it all the same, by another name or by address, and may read the object as anything. The
        parameter of a dead function holds nothing, and it gives nothing to the places it is copied to.
        """
        for node in sorted(sources - self._unentered):
            given = self._graph.keys[node][0] in _GIVEN
            unfed = not self._graph.back[node]
            hollow = node in self._hollow
            valueless = unfed or hollow
            if given and valueless:
                return f"no code gives {self._where(node)} a value, so what it points at as {record} is not known"
        return ""

    def _around(self, record: str, made: set[int]) -> str:
        """Why the object may lie inside another struct, at an offset that arithmetic gave its pointer."""
        graph = self._graph
        inside: set[int] = set()
        while bases := {base for node in made & graph.carved.keys() for base in graph.carved[node]} - inside:
            made = graph.sources(bases)
            inside |= made
        for node in graph.walk(inside):
            kind = graph.types[node]
            if kind is not None and _is_record(kind) and kind.base != record:
                return f"{record} lies inside {kind.base} at an offset that is not known: {self._where(node)}"
        return ""

    def _where(self, node: int) -> str:
        return self._graph.where.get(node) or " ".join(p for p in self._graph.keys[node] if p not in "*&")

    # The struct as a whole.

    def _refuse_in(self, record: str, spans: list[Span]) -> None:
        self._refuse_lost(record)
        self._refuse_objects(record)
        self._refuse_overlap(record, spans, f"{record} has ")
        family = self._family(record)
        if family.refusal:
            raise Unproven(family.refusal)
        for base, node in family.views.items():
            self._refuse_overlap(base, spans, f"the second view {base} at {self._where(node)} has ")
        places = self._records.places(record)
        for place in places:
            self._refuse_steps(record, place, spans, places)

    def _refuse_objects(self, record: str) -> None:
        """Refuse a global object that no code names, since something else must reach it, or that has a second name."""
        for name in sorted(self._world.objects.get(record, ())):
            if name not in self._world.named:
                raise Unproven(f"no code names the object {name}, so its reader is not known")
            why = self._stranger(name)
            if why:
                raise Unproven(why)

    def _refuse_lost(self, record: str) -> None:
        where = next((at for words, at in self._lost if record in words), None)
        if where is not None:
            raise Unproven(f"code that names {record} cannot be followed: {where}")

    def _bytes(self, node: int, record: str) -> str:
        """Why code reads the object as bytes or numbers here, or takes it out of the C of the tree."""
        graph = self._graph
        if node in graph.outside:
            return f"a pointer to {record} leaves the C code: {graph.outside[node]}"
        kind = graph.types[node]
        if _is_record(kind):
            return ""
        if node in graph.raw:
            return f"arithmetic on a pointer to {record} stands at {graph.raw[node]}"
        if kind is None or kind.is_carrier or not kind.points:
            return ""
        return f"a byte cast of {record} stands at {self._where(node)}" if kind.base != FUNCTION else ""

    def _view(self, node: int, record: str, family: Family) -> str:
        """Keep another struct type that the object is read as. One that steps can reach anything."""
        kind = self._graph.types[node]
        if kind is None or not _is_record(kind) or kind.base == record:
            return ""
        family.views.setdefault(kind.base, node)
        steps = self._graph.steps.get(node, Steps())
        if steps.unknown or steps.low or steps.high:
            return f"the second view {kind.base} at {self._where(node)} steps over {record}"
        return ""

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
        for node in sorted(self._graph.reach([start])) if apart else ():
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
        behind = steps.back if -1 in sides else ""
        loose = steps.unknown if place.single or 1 in sides else behind
        if loose or any(span.meets(known) for span in spans):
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
