"""What the readers of a tree of C code share: values, functions, and the names in sight."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Protocol

from cakeunbake.guard.cflow.graph import GLOBAL, Graph
from cakeunbake.guard.cflow.types import FUNCTION, POINTER, CType, Declared, TypeTable


@dataclass(frozen=True, slots=True)
class Value:
    """What an expression gives: its type, the places its pointer came from and the place it can be stored in."""

    type: CType
    nodes: tuple[int, ...] = ()
    places: tuple[int, ...] = ()
    number: int | None = None
    size_of: CType | None = None
    function: str = ""
    holds: CType | None = None
    """The type that a size is a whole number of."""
    before: Value | None = None
    """What a cast was made from, as long as nothing else was done to it."""


@dataclass(frozen=True)
class Signature:
    """A function of the tree: the name its nodes carry, its type, and whether its body is read."""

    key: str
    type: CType


@dataclass
class IndirectCall:
    """A call through a pointer: the places the pointer came from, and each argument."""

    callee: tuple[int, ...]
    arguments: list[Value]
    result: int
    at: str


@dataclass
class World:
    """What every function of the tree shares."""

    types: TypeTable
    graph: Graph = field(default_factory=Graph)
    functions: dict[str, Signature] = field(default_factory=dict)
    signatures: dict[str, Signature] = field(default_factory=dict)
    """Each function with a body by the name its nodes carry, which holds the file of a `static` one."""
    variables: dict[str, list[CType]] = field(default_factory=dict)
    """The types that files give each shared global. Two of them are two views of the same bytes."""
    objects: dict[str, set[str]] = field(default_factory=dict)
    """The names of the global objects of each struct type, arrays of it too."""
    named: set[str] = field(default_factory=set)
    """The globals that some code names, beyond declaring them."""
    bodies: set[str] = field(default_factory=set)
    texts: dict[str, list[list[str]]] = field(default_factory=dict)
    """The tokens of each way to read a function with a body."""
    direct: set[str] = field(default_factory=set)
    taken: set[str] = field(default_factory=set)
    indirect: list[IndirectCall] = field(default_factory=list)

    def signature(self, key: str) -> Signature | None:
        """The function whose nodes carry this name."""
        return self.signatures.get(key) or self.functions.get(key)

    def declare(self, one: Declared) -> None:
        """Keep the name of an object that holds a struct, and not a pointer to one."""
        if one.type.base != FUNCTION and POINTER not in one.type.steps:
            self.objects.setdefault(one.type.base, set()).add(one.name)

    def shared(self, name: str, kind: CType) -> int:
        """The node of a global that files share, as one that has this type."""
        known = self.variables.setdefault(name, [])
        plain = replace(kind, steps=(-1, *kind.steps[1:])) if kind.is_array else kind
        first = self.graph.node(GLOBAL, name)
        if plain not in known:
            known.append(plain)
        place = known.index(plain)
        if not place:
            return self.graph.typed(first, kind)
        node = self.graph.node(GLOBAL, name, f"as {place}")
        if self.graph.types[node] is None:
            self.graph.typed(node, kind)
            self.graph.same(first, node)
            self.graph.same(self.graph.address(first), self.graph.address(node))
        return node


class Names(Protocol):
    """The globals that a file sees."""

    def get(self, name: str) -> tuple[int, CType] | None:
        """The node and type of a global, or None for a name that is none."""


class FileNames(Names, Protocol):
    """The globals that a file sees, and its own `static` functions."""

    @property
    def functions(self) -> Mapping[str, Signature]:
        """Each `static` function of the file by its name."""


@dataclass
class Scope:
    """The names one function or one file sees before the shared ones."""

    name: str
    at: str
    functions: Mapping[str, Signature]
    variables: Names
    path: str
    locals: dict[str, tuple[int, CType]] = field(default_factory=dict)
