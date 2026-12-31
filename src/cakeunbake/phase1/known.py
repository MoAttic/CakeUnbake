"""What the map and the build know of one version, for the search for alignment padding."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

from cakeunbake.phase1.linked import Linked
from cakeunbake.phase1.model import Unit, read_symbols, symbols_path
from cakeunbake.phase1.padding import FILE_MARKERS, Known
from cakeunbake.phase1.spans import Spans

UNMATCHED = "unmatched"


class JudgedFunction(Protocol):
    """A function as the build judged it."""

    @property
    def address(self) -> int:
        """The address of its first byte."""

    @property
    def size(self) -> int:
        """Its bytes."""

    @property
    def state(self) -> str:
        """One of exact, fuzzy and unmatched."""


def known_of(
    folder: Path, linked: Linked | None, units: list[Unit], functions: Iterable[JudgedFunction], exact: Spans
) -> Known:
    """The owners of the bytes of one version.

    A linked tree proves its data by the object sections of the link map. Any other tree has the symbols and the data
    units of its tracked map in `folder`.
    """
    matched: Spans = []
    claimed: Spans = []
    for f in functions:
        (claimed if f.state == UNMATCHED else matched).append((f.address, f.address + f.size))
    if linked is not None:
        claimed += [(s.address, s.address + s.size) for s in linked.symbols]
        return Known(matched, exact, claimed, linked.objects)
    if symbols_path(folder).is_file():
        claimed += [(s.address, s.address + s.size) for s in read_symbols(folder) if s.name not in FILE_MARKERS]
    claimed += [(u.start, u.end) for u in units if u.kind != "code"]
    return Known(matched, exact, claimed)
