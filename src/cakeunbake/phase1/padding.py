"""Linker alignment padding inside the code and data regions, which the report counts as container.

A hole is a run of region bytes that no function, exact data, symbol, data unit or object section claims. A hole is
padding only when every proof holds, and any other byte stays in code or data:

- It is shorter than the alignment its end sits on, `ALIGNMENT` at most.
- Both ends touch matched functions, exact data or object sections of the link map. The end of the region is an end too.
- No symbol starts in it, with or without a size. A `FILE_MARKERS` label does not count.
- It is not the delay slot of a jump or branch.
- It holds only 0x00 (a MIPS nop) or only 0xFF. This is `alignment`.
- Or it holds other bytes, and the link map shows that they lie between two object sections and inside none. This is
  `slack`: what the buffer of the original linker held. Bytes of such a hole inside an object section must be 0x00.

A hole of other bytes in a tree without a link map is never padding.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field

from cakeunbake.binary.mips import WORD, has_delay_slot, words
from cakeunbake.phase1.spans import Spans, clip, merge, size, subtract
from cakeunbake.plugin import FILLS
from cakeunbake.program import Program, Region

ALIGNMENT = 16
"""The largest object alignment whose fill counts. A longer hole is unmapped code or data."""
FILE_MARKERS = frozenset({"gcc2_compiled.", "__gnu_compiled_c"})
"""The labels GCC writes at the start of each file. They name the file and no byte, so they claim nothing."""


@dataclass(frozen=True)
class Objects:
    """The object sections of a link map by address, and the address of every symbol of the linked ELF."""

    text: Spans = field(default_factory=list)
    other: Spans = field(default_factory=list)
    labels: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class Known:
    """What the map and the build know of a program, by address."""

    matched: Spans
    """Exact and fuzzy functions."""
    exact: Spans
    """Exact data."""
    claimed: Spans
    """Everything else that owns its bytes: unmatched functions, symbols, data units. An empty span is a label."""
    objects: Objects = field(default_factory=Objects)


@dataclass(frozen=True)
class Padding:
    """The padding spans of some regions."""

    alignment: Spans = field(default_factory=list)
    slack: Spans = field(default_factory=list)

    @property
    def total(self) -> int:
        """The bytes of both kinds."""
        return size(self.alignment) + size(self.slack)


@dataclass(frozen=True)
class _Edges:
    """The addresses where a proven neighbour ends and where one starts."""

    ends: frozenset[int]
    starts: frozenset[int]

    def hold(self, spans: Spans) -> bool:
        return all(a in self.ends and b in self.starts for a, b in spans)


def _edges(spans: Spans, region: Region) -> _Edges:
    return _Edges(frozenset(b for _, b in spans), frozenset([*(a for a, _ in spans), region.end]))


def _unproven(claimed: Spans, proven: Spans) -> Spans:
    """The claimed spans that do not lie inside proven ones."""
    starts = [a for a, _ in proven]

    def inside(start: int, end: int) -> bool:
        at = bisect.bisect_right(starts, start) - 1
        return at >= 0 and end <= proven[at][1]

    return [(a, b) for a, b in claimed if a < b and not inside(a, b)]


def _aligned(start: int, end: int) -> bool:
    """True when the hole is shorter than the alignment of its end."""
    return end - start < min(ALIGNMENT, end & -end)


def _uniform(gap: bytes) -> bool:
    return gap[:1] in FILLS and gap.count(gap[:1]) == len(gap)


def _after_jump(region: Region, data: bytes, start: int, *, little: bool) -> bool:
    """True when the hole opens with the delay slot of the word before it, which is an instruction."""
    at = start - region.vaddr
    return region.code and at >= WORD and has_delay_slot(words(data[at - WORD : at], little)[0])


@dataclass(frozen=True)
class _Ground:
    """What stands around the holes of one region."""

    taken: Spans
    """Every claimed byte."""
    proven: _Edges
    """The edges of matched functions, exact data and object sections, without the ones an unproven owner shares."""
    objects: _Edges
    placed: Spans
    """The merged object sections."""
    labels: frozenset[int]

    def admits(self, start: int, end: int) -> bool:
        """True for a short hole between proven neighbours that no label opens or splits."""
        if not _aligned(start, end) or not self.proven.hold([(start, end)]):
            return False
        return self.labels.isdisjoint(range(start, end))


def _ground(region: Region, known: Known) -> _Ground:
    low, high = region.vaddr, region.end
    objects = clip([*known.objects.text, *known.objects.other], low, high)
    own, other = (known.matched, known.exact) if region.code else (known.exact, known.matched)
    foreign = known.objects.other if region.code else objects
    matched = merge(clip(own, low, high))
    claimed = clip([*known.claimed, *foreign, *other], low, high)
    unproven = _unproven(claimed, merge([*matched, *objects]))
    edges = _edges([*matched, *objects], region)
    return _Ground(
        merge([*matched, *claimed]),
        _Edges(edges.ends - {b for _, b in unproven}, edges.starts - {a for a, _ in unproven}),
        _edges(objects, region),
        merge(objects),
        frozenset([*known.objects.labels, *(a for a, b in known.claimed if a == b)]),
    )


def region_padding(region: Region, data: bytes, known: Known, *, little: bool) -> Padding:
    """The padding spans of one region by address. `data` holds the bytes of the region."""
    low = region.vaddr
    ground = _ground(region, known)
    out = Padding()
    for start, end in subtract([(low, region.end)], ground.taken):
        if not ground.admits(start, end) or _after_jump(region, data, start, little=little):
            continue
        if _uniform(data[start - low : end - low]):
            out.alignment.append((start, end))
            continue
        slack = subtract([(start, end)], ground.placed)
        tail = subtract([(start, end)], slack)
        if slack and ground.objects.hold(slack) and not any(any(data[a - low : b - low]) for a, b in tail):
            out.alignment.extend(tail)
            out.slack.extend(slack)
    return out


@dataclass(frozen=True)
class ImagePadding:
    """The padding of an image by file offset, apart by the bucket it leaves."""

    code: Padding = field(default_factory=Padding)
    data: Padding = field(default_factory=Padding)


def program_padding(program: Program, known: Known, floor: int = 0) -> ImagePadding:
    """The padding of the regions of the image past the `floor` of the header.

    A compressed segment has no image bytes of its own, so its padding stays in its code or data.
    """

    def of(*, code: bool) -> Padding:
        alignment: Spans = []
        slack: Spans = []
        for region in program.regions:
            if region.code != code or region.nobits:
                continue
            data = program.data[region.offset : region.offset + region.size]
            found = region_padding(region, data, known, little=program.little)
            shift = region.offset - region.vaddr
            alignment += [(a + shift, b + shift) for a, b in found.alignment]
            slack += [(a + shift, b + shift) for a, b in found.slack]
        return Padding(merge(alignment, floor), merge(slack, floor))

    return ImagePadding(of(code=True), of(code=False))


def container_bucket(image: int, padding: ImagePadding) -> dict[str, object]:
    """The `container` block of a progress cart.

    `image` counts the bytes outside every code and data region: headers, tables and the fill between regions.
    `alignment` and `slack` count the padding that left the code and the data totals.
    """
    code, data = padding.code, padding.data
    return {
        "total": image + code.total + data.total,
        "image": image,
        "alignment": {"code": size(code.alignment), "data": size(data.alignment)},
        "slack": {"code": size(code.slack), "data": size(data.slack)},
    }
