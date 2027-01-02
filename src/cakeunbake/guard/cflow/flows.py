"""What the pointers of a tree say of the objects they point at, whatever the layouts are."""

from __future__ import annotations

from cakeunbake.guard.cflow.graph import FIELD, GLOBAL, PARAMETER, RETURN, Graph
from cakeunbake.guard.cflow.types import FUNCTION, SCALARS, VOID, CType

_GIVEN = frozenset({GLOBAL, FIELD, PARAMETER, RETURN})
_NO_RECORD = frozenset({VOID, FUNCTION, *SCALARS})


class Flows:
    """Answers about the places of one graph. Nothing enters a function of `dead`."""

    def __init__(self, graph: Graph, dead: frozenset[str]) -> None:
        self.graph = graph
        self._unentered, self._hollow = self._never_given(dead)

    def _never_given(self, dead: frozenset[str]) -> tuple[set[int], set[int]]:
        """The parameters of the dead functions, and the places that get a value from nothing but those."""
        graph = self.graph
        unentered = {n for n, key in enumerate(graph.keys) if key[0] == PARAMETER and key[1] in dead}
        roots = (n for n in range(len(graph.keys)) if not graph.back[n] and n not in unentered)
        return unentered, graph.reach(unentered) - graph.reach(roots)

    def unknown(self, record: str, sources: set[int]) -> str:
        """Why it is not known what a pointer to the object holds: no code gives one of its sources a value.

        Something sets it all the same, by another name or by address, and may read the object as anything. The
        parameter of a dead function holds nothing, and it gives nothing to the places it is copied to.
        """
        for node in sorted(sources - self._unentered):
            given = self.graph.keys[node][0] in _GIVEN
            unfed = not self.graph.back[node]
            hollow = node in self._hollow
            valueless = unfed or hollow
            if given and valueless:
                return f"no code gives {self.where(node)} a value, so what it points at as {record} is not known"
        return ""

    def around(self, record: str, made: set[int]) -> str:
        """Why the object may lie inside another struct, at an offset that arithmetic gave its pointer."""
        graph = self.graph
        inside: set[int] = set()
        while bases := {base for node in made & graph.carved.keys() for base in graph.carved[node]} - inside:
            made = graph.sources(bases)
            inside |= made
        for node in graph.walk(inside):
            kind = graph.types[node]
            if kind is not None and is_record(kind) and kind.base != record:
                return f"{record} lies inside {kind.base} at an offset that is not known: {self.where(node)}"
        return ""

    def where(self, node: int) -> str:
        """The line of the code that a place comes from, or its name."""
        return self.graph.where.get(node) or " ".join(p for p in self.graph.keys[node] if p not in "*&")

    def raw(self, node: int, record: str) -> str:
        """Why code reads the object as bytes or numbers here, or takes it out of the C of the tree."""
        graph = self.graph
        if node in graph.outside:
            return f"a pointer to {record} leaves the C code: {graph.outside[node]}"
        kind = graph.types[node]
        if is_record(kind):
            return ""
        if node in graph.raw:
            return f"arithmetic on a pointer to {record} stands at {graph.raw[node]}"
        if kind is None or kind.is_carrier or not kind.points:
            return ""
        return f"a byte cast of {record} stands at {self.where(node)}" if kind.base != FUNCTION else ""


def is_record(kind: CType | None) -> bool:
    """True for a pointer to a struct."""
    if kind is None or kind.is_array:
        return False
    return len(kind.steps) == 1 and kind.base not in _NO_RECORD
