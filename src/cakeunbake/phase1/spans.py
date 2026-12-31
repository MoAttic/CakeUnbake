"""Half open spans `(start, end)` of an image or an address space: joined, cut and measured."""

from __future__ import annotations

from collections.abc import Iterable

Spans = list[tuple[int, int]]


def merge(ranges: Iterable[tuple[int, int]], floor: int = 0) -> Spans:
    """The ranges sorted and joined where they touch, each cut to start at `floor` or later."""
    out: Spans = []
    for a, b in sorted((max(a, floor), b) for a, b in ranges):
        if a >= b:
            continue
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def subtract(spans: Spans, cut: Spans) -> Spans:
    """The spans with every byte of the merged, sorted `cut` ranges removed."""
    out: Spans = []
    for start, end in spans:
        at = start
        for low, high in cut:
            if high <= at or low >= end:
                continue
            if low > at:
                out.append((at, low))
            at = high
        if at < end:
            out.append((at, end))
    return out


def overlap(a: int, b: int, spans: Spans) -> int:
    """The bytes of [a, b) that the spans cover."""
    return sum(max(0, min(b, d) - max(a, c)) for c, d in spans)


def clip(spans: Iterable[tuple[int, int]], low: int, high: int) -> Spans:
    """The parts of the spans inside [low, high)."""
    return [(max(a, low), min(b, high)) for a, b in spans if a < high and b > low]


def size(spans: Iterable[tuple[int, int]]) -> int:
    """The bytes of spans that do not overlap."""
    return sum(b - a for a, b in spans)
