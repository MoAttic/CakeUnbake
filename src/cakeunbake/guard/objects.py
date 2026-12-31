"""Whether code can reach a global object by its address and not by its name.

A number in the source, or a second name that the linker gives the same bytes, points at an object without saying so.
`versions/<v>/symbols.tsv` tells where each object lies, so no dump is needed to find one.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Iterable

from cakeunbake.phase1.model import Symbol, read_symbols
from cakeunbake.project import Project

_NUMBER = re.compile(r"\b(0[xX][0-9a-fA-F]{5,8})[uUlL]*\b")
_WORD = re.compile(r"[A-Za-z_]\w*")
_HIGH = 0x80000000
"""The bit that an address of the console has and that a table may store without."""


class Objects:
    """The global objects of every version. `texts` is all the code of the tree."""

    def __init__(self, project: Project, texts: Iterable[str]) -> None:
        self._words: set[str] = set()
        numbers: set[int] = set()
        for text in texts:
            self._words.update(_WORD.findall(text))
            numbers.update(int(found, 0) for found in _NUMBER.findall(text))
        self._numbers = sorted(numbers | {number | _HIGH for number in numbers})
        folders = [project.version_dir(version.name) for version in project.versions]
        self._maps = [
            sorted((one for one in read_symbols(folder) if one.kind != "func"), key=lambda one: one.address)
            for folder in folders
            if (folder / "symbols.tsv").is_file()
        ]

    def stranger(self, name: str) -> str:
        """What reaches the bytes of an object without its name, or an empty string."""
        found = False
        for symbols in self._maps:
            for one in symbols:
                if one.name == name:
                    found = True
                    why = self._inside(one, symbols)
                    if why:
                        return why
        return "" if found else f"no symbols.tsv says where {name} lies"

    def _inside(self, one: Symbol, symbols: list[Symbol]) -> str:
        if not one.size:
            return f"{one.name} has no size in symbols.tsv"
        stop = one.address + one.size
        at = bisect_left(self._numbers, one.address)
        if at < len(self._numbers) and self._numbers[at] < stop:
            return f"the number 0x{self._numbers[at]:X} is an address inside {one.name}"
        first = bisect_left(symbols, one.address, key=lambda other: other.address)
        for other in symbols[first:]:
            if other.address >= stop:
                break
            if other.name != one.name and other.name in self._words:
                return f"{other.name} is a second name for bytes of {one.name}"
        return ""
