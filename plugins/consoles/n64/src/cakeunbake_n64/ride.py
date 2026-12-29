"""Time a platform from its place in each picture. It knows nothing about the program that moves it."""

from __future__ import annotations

import math
from collections.abc import Hashable, Sequence
from dataclasses import dataclass

from cakeunbake.parity.contract import ParityError
from cakeunbake_n64.scene import Vec

SAME = 0.01  # units within which two places are one
NEAR, FAR, MOVING = "near", "far", "moving"


@dataclass(frozen=True)
class Ride:
    """The way in units, the seconds of one way, and the seconds at the place of rest and at the other stop."""

    travel: Vec
    seconds: float
    rest: tuple[float, float]


def _runs(marks: Sequence[Hashable]) -> list[tuple[Hashable, int]]:
    """Each run of equal marks with its length."""
    out: list[tuple[Hashable, int]] = []
    for mark in marks:
        if out and out[-1][0] == mark:
            out[-1] = (mark, out[-1][1] + 1)
        else:
            out.append((mark, 1))
    return out


def _mark(place: Vec, near: Vec, far: Vec) -> str:
    if math.dist(place, near) < SAME:
        return NEAR
    return FAR if math.dist(place, far) < SAME else MOVING


def _mean(lengths: list[int], rate: int) -> float:
    return max(0.0, sum(lengths) / len(lengths) / rate)


def ride(near: Vec, places: Sequence[Vec], rate: int) -> Ride:
    """How a platform with this place of rest moves, at `rate` pictures a second.

    The program moves it once a game frame and a frame lasts some pictures, so each stop shows one frame longer than the
    rest and each way one frame shorter. A stop or a way that the watch cut off does not count.
    """
    far = max(places, key=lambda place: math.dist(place, near))
    if math.dist(near, far) < SAME:
        raise ParityError("a platform does not move while nobody rides it")
    runs = _runs([_mark(place, near, far) for place in places])
    held = sorted(length for _, length in _runs(places))
    frame = held[len(held) // 2]
    seen: dict[Hashable, list[int]] = {NEAR: [], FAR: [], MOVING: []}
    for (before, _), (mark, length), (after, _) in zip(runs, runs[1:], runs[2:], strict=False):
        if mark != MOVING:
            seen[mark].append(length - frame)
        elif before != after:
            seen[mark].append(length + frame)
    if not all(seen.values()):
        raise ParityError("a platform was not watched for a whole round")
    x, y, z = (b - a for a, b in zip(near, far, strict=True))
    return Ride((x, y, z), _mean(seen[MOVING], rate), (_mean(seen[NEAR], rate), _mean(seen[FAR], rate)))
