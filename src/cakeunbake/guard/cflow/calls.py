"""Joins each call through a pointer to the functions that the pointer may hold."""

from __future__ import annotations

from cakeunbake.guard.cflow.graph import PARAMETER, RETURN
from cakeunbake.guard.cflow.types import VOID, CType
from cakeunbake.guard.cflow.world import World


class Calls:
    """The calls through pointers of a tree whose code is all read."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.graph = world.graph

    def link(self, dead: frozenset[str]) -> None:
        """Join each call through a pointer to the functions the pointer may hold. Nothing holds a `dead` one."""
        world, graph = self.world, self.graph
        linked: set[tuple[int, str]] = set()
        calls: dict[int, list[int]] = {}
        for number, call in enumerate(world.indirect):
            for node in call.callee:
                calls.setdefault(node, []).append(number)
        grew = True
        while grew:
            found = {
                (number, key)
                for key in world.taken
                for node in graph.reach([graph.node("function", key)]) & calls.keys()
                for number in calls[node]
            }
            grew = not found <= linked
            for number, key in sorted(found - linked):
                self._link(number, key)
            linked |= found
        reached_names = {key for _, key in linked}
        loose = sorted(world.bodies - world.direct - reached_names - dead)
        for number, call in enumerate(world.indirect):
            if not self._is_certain(call.callee):
                self._link_loose(number, loose)

    def _is_certain(self, callee: tuple[int, ...]) -> bool:
        """True when everything a pointer may hold is a function named in the tree."""
        graph = self.graph
        roots = [n for n in graph.sources(callee) if not graph.back[n] or n in graph.outside]
        return bool(roots) and all(graph.keys[n][0] == "function" for n in roots)

    def _link(self, number: int, key: str) -> None:
        call = self.world.indirect[number]
        for place, value in enumerate(call.arguments):
            target = self.graph.node(PARAMETER, key, str(place))
            for node in value.nodes:
                self.graph.flow(node, target)
        self.graph.flow(self.graph.node(RETURN, key), call.result)

    def _link_loose(self, number: int, loose: list[str]) -> None:
        """A function that nothing calls, but that may be entered, may be what any pointer of its kind holds."""
        call = self.world.indirect[number]
        for place, value in enumerate(call.arguments):
            if value.nodes:
                shared = self._any_callee(len(call.arguments), place, loose)
                for node in value.nodes:
                    self.graph.flow(node, shared)

    def _any_callee(self, arity: int, place: int, loose: list[str]) -> int:
        """The place of one argument of every call through a pointer with this many arguments."""
        shared = self.graph.node("indirect", str(arity), str(place))
        if self.graph.types[shared] is None:
            self.graph.typed(shared, CType(VOID, ("*",)))
            for key in loose:
                target = self.graph.find(PARAMETER, key, str(place))
                if target is not None and self._arity(key) == arity:
                    self.graph.flow(shared, target)
        return shared

    def _arity(self, key: str) -> int:
        signature = self.world.signature(key)
        return len(signature.type.params) if signature else -1
