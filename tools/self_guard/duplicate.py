"""The duplicate rule: no run of whole statements stands in two functions with only its names and values changed.

A statement turns into tokens of its syntax tree. A local name becomes the number of its first use, and a number or a
text becomes its type. Called functions, members and upper case constants stay, so two runs are equal when one is a
copy of the other. Statements of one form count once toward the limit, so a list of like calls is no copy.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from typing import NamedTuple

from self_guard.config import Config
from self_guard.finding import Finding
from self_guard.source import Function, PythonFile, Tree, has_docstring, own_nodes

FIELDS = ("body", "orelse", "finalbody")


class Token(NamedTuple):
    """One token. A slot holds a local name, which a copy may change."""

    text: str
    slot: bool = False


class Place(NamedTuple):
    """The lines a run of statements takes in a file."""

    path: str
    first: int
    last: int


@dataclass(frozen=True)
class Statement:
    """A statement with its tokens."""

    node: ast.stmt

    @cached_property
    def tokens(self) -> tuple[Token, ...]:
        """The tokens in the order of the syntax tree."""
        return tuple(_tokens(self.node))

    @cached_property
    def form(self) -> tuple[str, ...]:
        """The tokens with every local name alike."""
        return tuple("" if token.slot else token.text for token in self.tokens)


def _tokens(node: ast.AST) -> Iterator[Token]:
    if isinstance(node, ast.Name):
        yield Token(node.id, slot=not node.id.isupper())
    elif isinstance(node, ast.arg):
        yield Token(node.arg, slot=True)
    elif isinstance(node, ast.Constant):
        yield Token(type(node.value).__name__)
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        yield Token(f"{node.func.id}()")
        for child in (*node.args, *node.keywords):
            yield from _tokens(child)
    else:
        yield Token(_label(node))
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, ast.expr_context):
                yield from _tokens(child)


def _label(node: ast.AST) -> str:
    """The kind of a node, with the name of a member or a keyword."""
    if isinstance(node, ast.Attribute):
        return f".{node.attr}"
    return f"{node.arg}=" if isinstance(node, ast.keyword) else type(node).__name__


def _key(statements: list[Statement]) -> tuple[str, ...]:
    """The tokens of a run with each local name as the number of its first use in the run."""
    slots: dict[str, str] = {}
    return tuple(
        slots.setdefault(token.text, f"${len(slots)}") if token.slot else token.text
        for statement in statements
        for token in statement.tokens
    )


def _blocks(function: Function) -> Iterator[list[Statement]]:
    """Each list of statements in a function, the docstring left out."""
    for node in (function, *own_nodes(function)):
        for name in FIELDS:
            body = getattr(node, name, None)
            if isinstance(body, list):
                yield [Statement(one) for one in body[has_docstring(node) :]]


def _shortest(block: list[Statement], start: int, limit: int) -> int | None:
    """The end of the shortest run from `start` whose different forms hold `limit` tokens."""
    forms: set[tuple[str, ...]] = set()
    total = 0
    for end in range(start, len(block)):
        form = block[end].form
        if form not in forms:
            forms.add(form)
            total += len(form)
        if total >= limit:
            return end + 1
    return None


def runs(file: PythonFile, limit: int) -> Iterator[tuple[tuple[str, ...], Place]]:
    """The key and the place of each shortest run of a file. A longer copy starts with one of them."""
    for function in file.functions:
        for block in _blocks(function):
            for start in range(len(block)):
                end = _shortest(block, start, limit)
                if end is not None:
                    last = block[end - 1].node
                    place = Place(file.path, block[start].node.lineno, last.end_lineno or last.lineno)
                    yield _key(block[start:end]), place


def _apart(places: list[Place]) -> list[Place]:
    """The places with no line in common with one before them."""
    out: list[Place] = []
    for place in sorted(places):
        if not out or out[-1].path != place.path or out[-1].last < place.first:
            out.append(place)
    return out


def _merged(copies: list[tuple[Place, Place]]) -> Iterator[tuple[Place, Place]]:
    """Runs that touch become one, each with the place of its first copy."""
    current: tuple[Place, Place] | None = None
    for place, other in sorted(copies):
        if current and current[0].path == place.path and place.first <= current[0].last + 1:
            whole = Place(place.path, current[0].first, max(current[0].last, place.last))
            current = whole, current[1]
            continue
        if current:
            yield current
        current = place, other
    if current:
        yield current


def check(tree: Tree, config: Config) -> list[Finding]:
    """Both places of each copy among the sources. The amount is the copied lines."""
    groups: dict[tuple[str, ...], list[Place]] = defaultdict(list)
    for file in tree.source:
        for key, place in runs(file, config.limits.duplicate_tokens):
            groups[key].append(place)
    copies: list[tuple[Place, Place]] = []
    for places in map(_apart, groups.values()):
        if len(places) > 1:
            copies += [(place, places[0] if place != places[0] else places[1]) for place in places]
    return [
        Finding(
            place.path,
            place.first,
            "clean.duplicate-code",
            f"lines {place.first} to {place.last} repeat {other.path}:{other.first}",
            place.last - place.first + 1,
        )
        for place, other in _merged(copies)
    ]
