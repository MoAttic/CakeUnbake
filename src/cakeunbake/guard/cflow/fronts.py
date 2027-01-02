"""Tables that lie in front of a header: `(Part *)head - head->count` is the first of `count` parts that end at it.

Such a pointer never points at the header, so the table is an object of its own. That holds only while the bytes in
front of every header that the pointer may hold are not known as anything else, and while the count is the header's own.
"""

from __future__ import annotations

from collections.abc import Iterable

from cakeunbake.guard.cflow.flows import Flows
from cakeunbake.guard.cflow.graph import ADDRESS, FIELD, Front, Steps
from cakeunbake.guard.cflow.records import Place, Records, Span
from cakeunbake.guard.editions import Unproven


class Fronts:
    """The tables of one tree that lie in front of a header."""

    def __init__(self, flows: Flows, records: Records) -> None:
        self._flows = flows
        self._graph = flows.graph
        self._records = records
        self._heads: dict[int, set[str]] = {}
        for front in self._graph.fronts.values():
            for node in front.header:
                self._heads.setdefault(node, set()).add(front.table)

    def before(self, node: int) -> str:
        """The struct of a table that code finds in front of what this place points at, or an empty string."""
        return min(self._heads.get(node, {""}))

    def refusal(self, node: int) -> str:
        """Why the table that this place points at may share its bytes with something else, or an empty string."""
        front = self._graph.fronts.get(node)
        if front is None:
            return ""
        sources = self._graph.sources(front.header)
        why = self._count(front) or self._flows.unknown(front.kind, sources) or self._flows.around(front.table, sources)
        tried = (self._header(one, front) for one in self._graph.walk(sources))
        why = why or next((one for one in tried if one), "")
        return f"the table of {front.table} in front of {front.kind} at {front.at}: {why}" if why else ""

    def _count(self, front: Front) -> str:
        """Why the count of the table is not surely a field of the header."""
        graph = self._graph
        pending = list(front.count)
        seen = set(pending)
        for node in pending:
            if node in graph.outside:
                return f"its count at {self._flows.where(node)} is set by code that is not read"
            if graph.keys[node][:2] == (FIELD, front.kind):
                continue
            if node in graph.loose or not graph.back[node]:
                return f"its count is no field of {front.kind} alone"
            fresh = graph.back[node] - seen
            seen |= fresh
            pending += fresh
        return ""

    def _header(self, node: int, front: Front) -> str:
        """Why a place that holds the header says that its front is no table of this struct alone."""
        graph = self._graph
        where = self._flows.where(node)
        key = graph.keys[node]
        alone = key[0] == ADDRESS and key[1] != FIELD
        if alone or node in graph.made:
            return f"what lies in front of {where} is not known"
        if self._heads.get(node, {front.table}) != {front.table}:
            return f"another table lies in front of it at {where}"
        kind = graph.types[node]
        if kind is None or not kind.points:
            return self._flows.raw(node, front.kind)
        if graph.steps.get(node, Steps()) != Steps():
            return f"the header steps at {where}"
        if kind.base == front.table:
            return f"the header itself is read as {front.table} at {where}"
        return self._flows.raw(node, front.kind)

    def refuse_edges(self, node: int) -> None:
        """Refuse a table in front of a header that another struct holds, unless an array of the table ends there."""
        front = self._graph.fronts.get(node)
        for one in self._graph.sources(front.header) if front else ():
            key = self._graph.keys[one]
            if front and key[0] == ADDRESS:
                _, _, owner, name = key
                held = self._records.places(owner)
                places = [place for place in held if (place.owner, place.name) == (owner, name)]
                if not all(_array(front.table, place, held) for place in places):
                    raise Unproven(f"{owner} holds no array of {front.table} right in front of {name}")

    def refuse_reach(self, node: int, place: Place, spans: Iterable[Span], places: tuple[Place, ...]) -> None:
        """Refuse a table that starts from the address of this field and may cover a range in front of it."""
        table = self.before(node)
        array = _array(table, place, places) if table else None
        for span in spans if table else ():
            inside = array is not None and array.span.start <= span.start and span.stop <= array.span.stop
            if span.start < place.span.start and not inside:
                raise Unproven(f"a table of {table} in front of {place.owner}.{place.name} may reach it")


def _array(table: str, place: Place, places: Iterable[Place]) -> Place | None:
    """The array of the table's struct that ends where this field starts."""
    return next((one for one in places if one.kind == table and one.span.stop == place.span.start), None)
