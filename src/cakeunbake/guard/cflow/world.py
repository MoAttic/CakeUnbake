"""What the readers of a tree of C code share: values, functions, and the names in sight."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from cakeunbake.guard.cflow.graph import Graph
from cakeunbake.guard.cflow.types import CType, TypeTable


@dataclass(frozen=True, slots=True)
class Value:
    """What an expression gives: its type, the places its pointer came from and the place it can be stored in."""

    type: CType
    nodes: tuple[int, ...] = ()
    places: tuple[int, ...] = ()
    number: int | None = None
    size_of: CType | None = None
    function: str = ""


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
    variables: dict[str, CType] = field(default_factory=dict)
    bodies: set[str] = field(default_factory=set)
    direct: set[str] = field(default_factory=set)
    taken: set[str] = field(default_factory=set)
    indirect: list[IndirectCall] = field(default_factory=list)

    def signature(self, key: str) -> Signature | None:
        """The function whose nodes carry this name."""
        return self.signatures.get(key) or self.functions.get(key)


@dataclass
class Scope:
    """The names one function or one file sees before the shared ones."""

    name: str
    at: str
    functions: Mapping[str, Signature]
    variables: Mapping[str, tuple[int, CType]]
    locals: dict[str, tuple[int, CType]] = field(default_factory=dict)
