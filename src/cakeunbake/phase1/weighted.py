"""Standardized progress: the one weighted figure of a version and of a project.

Every image byte sits in one of four disjoint buckets: code, data, blobs and container. Container (executable format
and linker bytes) weighs nothing. Dead and unreferenced code stays in code. A binary with blobs weighs code 80,
data 12 and blobs 8. A binary without blobs weighs code 80/92 and data 12/92. A project is the plain mean of its
versions. All arithmetic is exact, and a percentage is floored only when it is shown.

A bucket of no bytes holds nothing left to match, so its share is whole.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Any

FILL_KINDS = frozenset({"padding", "fill"})
"""The kinds of a decoded blob entry that can be alignment fill."""
ASSET_WEIGHTS = (Fraction(80, 100), Fraction(12, 100), Fraction(8, 100))
"""The weights of code, data and blobs of a binary that carries blobs."""
EXECUTABLE_WEIGHTS = (Fraction(80, 92), Fraction(12, 92))
"""The weights of code and data of a binary without blobs."""


@dataclass(frozen=True)
class Decoded:
    """The decoded blob entries `[name, start, size, kind]`, apart by how far they are proven."""

    exact: list[list[Any]]
    estimate: list[list[Any]]


def split_fill(decoded: Decoded, data: bytes) -> tuple[Decoded, list[tuple[int, int]]]:
    """The decoded blob entries `[name, start, size, kind]` without their alignment fill, and the fill spans.

    A decoder that reads fill proves it, but the bytes are still linker alignment fill: they belong to the container,
    not to the blobs. An entry is fill when its kind says so and it holds only 0x00 or only 0xFF.
    """
    fill: list[tuple[int, int]] = []

    def keep(entry: list[Any]) -> bool:
        _name, start, size, kind = entry
        gap = data[start : start + size]
        if kind not in FILL_KINDS or gap[:1] not in (b"\x00", b"\xff") or gap.count(gap[:1]) != size:
            return True
        fill.append((start, start + size))
        return False

    exact = [e for e in decoded.exact if keep(e)]
    estimate = [e for e in decoded.estimate if keep(e)]
    return replace(decoded, exact=exact, estimate=estimate), fill


@dataclass(frozen=True)
class Score:
    """The strict clean exact share, and the byte matched reach beside it."""

    exact: Fraction
    reach: Fraction


def _weigh(weights: tuple[Fraction, ...], parts: list[tuple[int, int]]) -> Fraction:
    shares = (Fraction(done, total) if total else Fraction(1) for done, total in parts)
    return sum((w * s for w, s in zip(weights, shares, strict=True)), Fraction(0))


def version_score(cart: dict[str, Any]) -> Score:
    """The weighted score of one `progress.json` cart."""
    code, data, blobs = cart["code"], cart["data"], cart["blobs"]
    exact = [(int(code["exact"]), int(code["total"])), (int(data["exact"]), int(data["total"]))]
    fuzzy = [int(code["fuzzy"]), int(data["fuzzy"])]
    weights: tuple[Fraction, ...] = EXECUTABLE_WEIGHTS
    if int(blobs["total"]):
        exact.append((int(blobs["decoded"]), int(blobs["total"])))
        fuzzy.append(int(blobs["estimate"]))
        weights = ASSET_WEIGHTS
    reach = [(done + more, total) for (done, total), more in zip(exact, fuzzy, strict=True)]
    return Score(_weigh(weights, exact), _weigh(weights, reach))


def overall(carts: Sequence[dict[str, Any]]) -> Score:
    """The mean of the versions, each weighing the same."""
    scores = [version_score(cart) for cart in carts]
    return Score(
        sum((s.exact for s in scores), Fraction(0)) / len(scores),
        sum((s.reach for s in scores), Fraction(0)) / len(scores),
    )


def floor_percent(share: Fraction) -> float:
    """The share as a percentage floored to two places."""
    return (10000 * share.numerator // share.denominator) / 100
