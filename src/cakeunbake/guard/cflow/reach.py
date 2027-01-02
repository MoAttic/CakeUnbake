"""Whether any code of a tree can reach a range of bytes in a struct without naming a field of that range.

The question is asked for the struct itself and for every struct that holds it by value. Code reaches the range when a
pointer to the object is read as bytes, as a number or as another struct that has a field there, when it goes to code
that is not C here, or when a pointer to a field near the range steps into it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from cakeunbake.guard.cflow.flows import Flows, is_record
from cakeunbake.guard.cflow.fronts import Fronts
from cakeunbake.guard.cflow.graph import ADDRESS, FIELD, Steps
from cakeunbake.guard.cflow.program import Program
from cakeunbake.guard.cflow.records import Place, Records, Span, beside
from cakeunbake.guard.cflow.types import CType
from cakeunbake.guard.editions import Unproven
from cakeunbake.guard.layout import BYTE_BITS, POINTER, Layouts


@dataclass
class Family:
    """What the places that may hold a pointer to an object of a struct say of it.

    Those are the places that a pointer to one flows to, and the places such a pointer comes from with all they flow
    to. `refusal` is why no range of the struct can be proven, or an empty string. `views` is each other struct type
    the object is read as, with one place that does so. `made` is each call that makes one, and `fronts` each table of
    them in front of a header.
    """

    refusal: str = ""
    views: dict[str, int] = field(default_factory=dict)
    made: list[int] = field(default_factory=list)
    fronts: list[int] = field(default_factory=list)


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
        self._pools = program.pools
        self._shared = program.shared
        self._reads = reads
        self._pointers: dict[str, list[int]] = {}
        for node, kind in enumerate(self._graph.types):
            if is_record(kind) and kind is not None:
                self._pointers.setdefault(kind.base, []).append(node)
        self._families: dict[str, Family] = {}
        self._join_twins()
        self._flows = Flows(program.graph, program.dead)
        self._fronts = Fronts(self._flows, self._records)

    def refuse(self, record: str, name: str) -> None:
        """Raise `Unproven` when code can reach the bytes of this field of a struct in any edition that has it."""
        core = self._records.core(record)
        if not any(self._records.each(lambda: self._refuse_edition(core, name))):
            raise Unproven(f"no edition of {record} has the field {name}")

    def _refuse_edition(self, record: str, name: str) -> bool:
        slot = next((one for one in self._records.shape(record).fields if one.name == name), None)
        if slot is None:
            return False
        start = slot.offset * BYTE_BITS + (slot.bit or 0)
        span = Span(start, start + (slot.width or slot.size * BYTE_BITS))
        self._refuse_in(record, [span])
        for outer, place in self._records.holding(record):
            self._refuse_in(outer, [span.moved(at) for at in place.elements()])
        return True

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
            found.refusal = self._tried(record, own, found) or self._flows.unknown(record, sources)
            if not found.refusal and (shared := self._tried(record, sources, found)):
                found.refusal = f"{shared}, through a place that other objects share"
            found.refusal = found.refusal or self._flows.around(record, sources)
            found.made = sorted(sources & self._pools.keys())
            found.fronts = sorted(sources & self._graph.fronts.keys())
            found.refusal = found.refusal or next(filter(None, map(self._fronts.refusal, found.fronts)), "")
            found.refusal += self._blame(own, sources) if found.refusal else ""
        return self._families[record]

    def _blame(self, own: Iterable[int], sources: set[int]) -> str:
        """The call nearest to the struct that would give an object of its own if its function were an allocator."""
        cast = {one for node in own for one in self._graph.back[node]}
        calls = (cast or sources) & sources & self._shared.keys()
        if not calls:
            return ""
        return f". The call at {self._flows.where(min(calls))} gives no new object: {self._shared[min(calls)]}"

    def _tried(self, record: str, starts: Iterable[int], family: Family) -> str:
        """The first refusal among the places that these pointers flow to."""
        tried = (
            self._flows.raw(n, record) or self._view(n, record, family) or self._front(n, record)
            for n in self._graph.walk(starts)
        )
        return next((why for why in tried if why), "")

    def _front(self, node: int, record: str) -> str:
        """Why a table that code finds in front of the object may reach it: its last element lies beside it."""
        table = self._fronts.before(node)
        return f"a table of {table} is found in front of {record} at {self._flows.where(node)}" if table else ""

    # The struct as a whole.

    def _refuse_in(self, record: str, spans: list[Span]) -> None:
        self._refuse_lost(record)
        self._refuse_objects(record)
        self._refuse_overlap(record, spans, f"{record} has ")
        family = self._family(record)
        if family.refusal:
            raise Unproven(family.refusal)
        for node in family.made:
            self._refuse_made(record, node)
        for node in family.fronts:
            self._fronts.refuse_edges(node)
        for base, node in family.views.items():
            self._refuse_overlap(base, spans, f"the second view {base} at {self._flows.where(node)} has ")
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

    def _refuse_made(self, record: str, node: int) -> None:
        """Refuse an object of an allocator that is no whole number of the struct, or whose pool has a second name."""
        made = self._graph.made[node]
        place, names = self._pools[node]
        number = made.numbers[place]
        whole = number is not None and number > 0 and not number % self._records.shape(record).size
        if made.units[place] != CType(record) and not whole:
            raise Unproven(f"the size that {made.function} takes at {made.at} is no whole number of {record}")
        why = next(filter(None, map(self._stranger, sorted(names))), "")
        if why:
            raise Unproven(why)

    def _refuse_lost(self, record: str) -> None:
        where = next((at for words, at in self._lost if record in words), None)
        if where is not None:
            raise Unproven(f"code that names {record} cannot be followed: {where}")

    def _view(self, node: int, record: str, family: Family) -> str:
        """Keep another struct type that the object is read as. One that steps can reach anything."""
        kind = self._graph.types[node]
        if kind is None or not is_record(kind) or kind.base == record:
            return ""
        family.views.setdefault(kind.base, node)
        steps = self._graph.steps.get(node, Steps())
        if steps.unknown or steps.low or steps.high:
            return f"the second view {kind.base} at {self._flows.where(node)} steps over {record}"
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
        start = self._graph.find(ADDRESS, FIELD, place.owner, place.name)
        if start is None:
            return
        apart = [span for span in spans if not span.meets(place.span)]
        sides = {beside(place, span, places) for span in apart}
        name = f"{record}.{place.name}"
        for node in sorted(self._graph.reach([start])) if apart else ():
            self._refuse_index(node, place, apart, sides)
            self._refuse_loose(node, place, sides, name)
            self._fronts.refuse_reach(node, place, apart, places)
            kind = self._graph.types[node]
            if kind is not None and is_record(kind) and kind.base != place.kind:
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
            where = steps.unknown or self._flows.where(node)
            raise Unproven(f"an index past {place.owner}.{place.name} reaches it at {where}")

    def _refuse_loose(self, node: int, place: Place, sides: set[int], name: str) -> None:
        graph = self._graph
        if node in graph.raw and place.stride > BYTE_BITS:
            raise Unproven(f"arithmetic on a pointer to {name} stands at {graph.raw[node]}")
        if node in graph.outside and 1 in sides:
            raise Unproven(f"a pointer to {name} beside it leaves the C code: {graph.outside[node]}")
