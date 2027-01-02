"""The editions of a piece of code: which of its lines a build reads, by the names that the build defines."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from itertools import combinations

from cakeunbake.guard.cflow.conditions import ALWAYS, DEFINED, Cut, Path, cut
from cakeunbake.guard.fields import DIRECTIVE

Build = frozenset[str]
"""The names that a build defines, among those that conditions ask for."""
PLAIN: Build = frozenset()
_TRUTH = re.compile(r"[\s()!&|01]*")
_BRANCHES = re.compile(r"[ \t]*#[ \t]*(?:if|el|endif)")
_EMPTY_DEFINE = re.compile(r"[ \t]*#[ \t]*define[ \t]+(\w+)[ \t]*")


_MOST_NAMES = 5
"""More names than this tell more builds apart than can be worked out one by one."""


class Unproven(Exception):
    """Why something about a slot cannot be shown."""


class Absent(Unproven):
    """A type that a build does not have, though others do."""


@dataclass(frozen=True)
class Branch:
    """The conditionals around a piece of code."""

    path: Path
    _cut: Cut = field(repr=False, compare=False)

    def names(self) -> Build | None:
        """The names whose definition decides whether a build reads the code, or None when more than that does."""
        asked = [one for group, branch in self.path for one in self._cut.groups[group][: branch + 1]]
        if not all(_TRUTH.fullmatch(DEFINED.sub("", one)) for one in asked):
            return None
        return frozenset(a or b for one in asked for a, b in DEFINED.findall(one)) - ALWAYS

    def stands(self, build: Build) -> bool:
        """True when a build that defines these names reads the code."""
        return all(self._cut.branch(group, build | ALWAYS) == branch for group, branch in self.path)


Pieces = list[tuple[Branch, str]]


class Conditionals:
    """One file cut at its conditionals. The guard that lets a header be read once is no condition."""

    def __init__(self, code: str) -> None:
        self._code = code
        self._cut = cut(code)
        self._starts = [start for _, start, _ in self._cut.parts]
        self._guards: set[int] = set()
        for directive in DIRECTIVE.finditer(code):
            found = _EMPTY_DEFINE.fullmatch(directive.group(0))
            path = self._cut.around(directive.start())
            if found and path and self._cut.groups[path[-1][0]][: path[-1][1] + 1] == [f"!defined({found.group(1)})"]:
                self._guards.add(path[-1][0])

    def at(self, offset: int) -> Branch:
        """The conditionals around an offset of the code."""
        return self._branch(self._cut.around(offset))

    def _branch(self, path: Path) -> Branch:
        return Branch(tuple(one for one in path if one[0] not in self._guards), self._cut)

    def splits(self, start: int, stop: int) -> bool:
        """True when the code between two offsets holds one end of a conditional alone, or another directive."""
        inside = DIRECTIVE.finditer(self._code, start, stop)
        return self.at(start) != self.at(stop) or any(not _BRANCHES.match(one.group(0)) for one in inside)

    def pieces(self, start: int, stop: int) -> Pieces:
        """The code between two offsets, cut where the conditionals around it change."""
        out: Pieces = []
        for number in range(bisect_right(self._starts, start) - 1, bisect_right(self._starts, stop)):
            text, at, path = self._cut.parts[number]
            out.append((self._branch(path), text[max(0, start - at) : max(0, stop - at)]))
        return out


def standing(pieces: Iterable[tuple[Branch, str]], build: Build) -> str:
    """The code that a build reads, with the rest blanked."""
    return "".join(text if branch.stands(build) else re.sub(r"[^\n]", " ", text) for branch, text in pieces)


def subsets(names: Build) -> Iterator[Build]:
    """Every build that a set of names can tell apart, the one that defines fewest first."""
    for count in range(len(names) + 1):
        yield from map(frozenset, combinations(sorted(names), count))


class Editions:
    """Works something out for one build after another, and learns from the conditions it meets which builds differ."""

    def __init__(self) -> None:
        self._build = PLAIN
        self._asked = PLAIN
        """The names that the conditions met so far ask for."""

    def each[T](self, read: Callable[[Build], T]) -> dict[Build, T]:
        """What `read` gives in each build that the conditions it meets tell apart, without those it is absent from."""
        found: dict[Build, T | Absent] = {}
        names = PLAIN
        outer, self._asked = self._asked, PLAIN
        try:
            while missing := [build for build in subsets(names) if build not in found]:
                found |= {build: _tried(read, build) for build in missing}
                names |= self._asked
                if len(names) > _MOST_NAMES:
                    raise Unproven(f"its layout hangs on {len(names)} names: {', '.join(sorted(names))}")
        finally:
            self._asked |= outer
        out = {build: one for build, one in found.items() if not isinstance(one, Absent)}
        if not out and isinstance(why := found[PLAIN], Absent):
            raise why
        return out

    def _stands(self, branch: Branch) -> bool:
        names = branch.names()
        if names is None:
            raise Unproven("a condition in its layout asks for more than whether a name is defined")
        self._asked |= names
        return branch.stands(self._build)


def _tried[T](read: Callable[[Build], T], build: Build) -> T | Absent:
    """What `read` gives in a build, or why the build has none."""
    try:
        return read(build)
    except Absent as why:
        return why
