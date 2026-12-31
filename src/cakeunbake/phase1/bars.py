"""The text bars of the README progress block. A percentage is floored when it is shown."""

from __future__ import annotations

from fractions import Fraction
from typing import Any

from cakeunbake.phase1.weighted import Score, floor_percent

LABEL = 9
"""The width of the row labels of one version: `functions` fills it."""


def _floor_pct(part: int, total: int) -> float:
    return floor_percent(Fraction(int(part), int(total))) if total else 0.0


def bar(exact: int, reach: int, total: int, width: int = 20) -> str:
    """The bar of a share: solid for exact bytes, shaded up to the bytes that match."""
    if total <= 0:
        return "░" * width
    solid = max(0, min(width, (int(exact) * width) // int(total)))
    reach_cells = max(solid, min(width, (int(reach) * width) // int(total)))
    partial = reach_cells - solid
    return "█" * solid + "▒" * partial + "░" * (width - solid - partial)


def row(label: str, width: int, exact: int, reach: int, total: int) -> str:
    """A counted row: its bar, its exact share, the matched share where it is further, and the counts."""
    percent = _floor_pct(exact, total)
    fuzzy = _floor_pct(reach, total)
    suffix = f" (~{fuzzy:.2f}%)" if fuzzy != percent else ""
    return f"{label.ljust(width)} [{bar(exact, reach, total)}]  {percent:5.2f}%{suffix}  {exact:,} of {total:,}"


def linking_row(cart: dict[str, Any]) -> str:
    """The row of the container bytes: all are accounted, so its bar is whole, also of no bytes. It has no weight."""
    held = int(cart["container"]["total"])
    return f"{'linking'.ljust(LABEL)} [{bar(1, 1, 1)}]  100.00%  {held:,} of {held:,}"


def score_row(label: str, width: int, score: Score) -> str:
    """A weighted row: the strict share, then the byte matched reach where it is further."""
    exact, reach = score.exact, score.reach
    total = exact.denominator * reach.denominator
    done, far = exact.numerator * reach.denominator, reach.numerator * exact.denominator
    percent, fuzzy = _floor_pct(done, total), _floor_pct(far, total)
    suffix = f" (~{fuzzy:.2f}%)" if fuzzy != percent else ""
    return f"{label.ljust(width)} [{bar(done, far, total)}]  {percent:5.2f}%{suffix}"
