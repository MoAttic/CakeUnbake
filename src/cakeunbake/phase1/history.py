"""Progress history: signed percentage and denominator deltas from git history of progress.json.

Walks `git log --reverse -- progress.json`, parses schema 2 carts, and computes percentage deltas
(`+` or `-`) and denominator changes whenever discovery or matching shifts completion across versions.
The `all` figure is the weighted score of `phase1/weighted.py`, strict with its byte matched reach beside it.
A snapshot whose carts hold no `container` bytes was not split into the four buckets, so it is not scored: it is
counted and named under the table.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from cakeunbake.phase1.weighted import Score, floor_percent, overall
from cakeunbake.project import ProjectError


def _floor_pct(part: int, total: int) -> float:
    return (10000 * int(part) // int(total)) / 100 if total else 0.0


@dataclass(frozen=True)
class Metrics:
    score: Score
    code_matched: int
    code_total: int
    data_matched: int
    data_total: int
    funcs_matched: int
    funcs_total: int
    blobs_decoded: int
    blobs_total: int

    @property
    def all_pct(self) -> float:
        return floor_percent(self.score.exact)

    @property
    def reach_pct(self) -> float:
        return floor_percent(self.score.reach)

    @property
    def code_pct(self) -> float:
        return _floor_pct(self.code_matched, self.code_total)

    @property
    def data_pct(self) -> float:
        return _floor_pct(self.data_matched, self.data_total)

    @property
    def funcs_pct(self) -> float:
        return _floor_pct(self.funcs_matched, self.funcs_total)

    @property
    def blobs_pct(self) -> float | None:
        """None when no version carries blobs."""
        return _floor_pct(self.blobs_decoded, self.blobs_total) if self.blobs_total else None


@dataclass(frozen=True)
class HistoryEntry:
    sha: str
    short_sha: str
    date: str
    subject: str
    all_pct: float
    reach_pct: float
    code_pct: float
    data_pct: float
    funcs_pct: float
    blobs_pct: float | None
    delta_all_pct: float
    delta_reach_pct: float
    delta_code_pct: float
    delta_data_pct: float
    delta_funcs_pct: float
    delta_blobs_pct: float | None
    funcs_matched: int
    funcs_total: int
    delta_funcs_matched: int
    delta_funcs_total: int
    notes: list[str]


@dataclass(frozen=True)
class History:
    entries: list[HistoryEntry]
    unscored: int
    """The snapshots measured before the four buckets."""


def parse_progress(raw: dict[str, Any]) -> Metrics | None:
    """The figures of one schema 2 progress.json, or none when it was measured before the four buckets."""
    carts = raw.get("carts")
    if raw.get("schema") != 2 or not isinstance(carts, list) or not carts:
        return None
    if not all(isinstance(cart, dict) and "container" in cart for cart in carts):
        return None

    def total(part: str, figure: str) -> int:
        return sum(int(cart[part][figure]) for cart in carts)

    return Metrics(
        score=overall(carts),
        code_matched=total("code", "exact"),
        code_total=total("code", "total"),
        data_matched=total("data", "exact"),
        data_total=total("data", "total"),
        funcs_matched=total("functions", "exact"),
        funcs_total=total("functions", "total"),
        blobs_decoded=total("blobs", "decoded"),
        blobs_total=total("blobs", "total"),
    )


def _git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "core.quotepath=off", "-C", str(root), *args], capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        raise ProjectError(f"git {' '.join(args)}: {proc.stderr.strip() or 'failed'}")
    return proc.stdout


def _diff_notes(prev: Metrics, cur: Metrics) -> list[str]:
    notes: list[str] = []
    if cur.funcs_total != prev.funcs_total:
        notes.append(f"funcs total {prev.funcs_total:,} to {cur.funcs_total:,}")
    if cur.code_total != prev.code_total:
        notes.append(f"code total {prev.code_total:,} to {cur.code_total:,}")
    if cur.data_total != prev.data_total:
        notes.append(f"data total {prev.data_total:,} to {cur.data_total:,}")
    if cur.blobs_total != prev.blobs_total:
        notes.append(f"blobs total {prev.blobs_total:,} to {cur.blobs_total:,}")
    return notes


def extract_history(root: Path, progress_path: str = "progress.json") -> History:
    """Extract every commit where progress.json percentages or totals changed."""
    log_out = _git(root, "log", "--reverse", "--format=%H\x1f%cI\x1f%s", "--", progress_path)
    entries: list[HistoryEntry] = []
    prev: Metrics | None = None
    unscored = 0

    for line in log_out.splitlines():
        if not line.strip():
            continue
        parts = line.split("\x1f", 2)
        if len(parts) != 3:
            continue
        sha, date_iso, subject = parts
        proc = subprocess.run(
            ["git", "-C", str(root), "show", f"{sha}:{progress_path}"], capture_output=True, text=True, check=False
        )
        if proc.returncode != 0:
            continue
        try:
            raw = json.loads(proc.stdout)
        except json.JSONDecodeError:
            continue
        cur = parse_progress(raw)
        if cur is None:
            unscored += 1
            continue

        if prev is None:
            d_all = round(cur.all_pct, 2)
            d_reach = round(cur.reach_pct, 2)
            d_code = round(cur.code_pct, 2)
            d_data = round(cur.data_pct, 2)
            d_funcs = round(cur.funcs_pct, 2)
            d_blobs = cur.blobs_pct
            d_fm = cur.funcs_matched
            d_ft = cur.funcs_total
            notes = ["initial snapshot"]
            changed = True
        else:
            d_all = round(cur.all_pct - prev.all_pct, 2)
            d_reach = round(cur.reach_pct - prev.reach_pct, 2)
            d_code = round(cur.code_pct - prev.code_pct, 2)
            d_data = round(cur.data_pct - prev.data_pct, 2)
            d_funcs = round(cur.funcs_pct - prev.funcs_pct, 2)
            was, now = prev.blobs_pct, cur.blobs_pct
            d_blobs = None if was is None or now is None else round(now - was, 2)
            d_fm = cur.funcs_matched - prev.funcs_matched
            d_ft = cur.funcs_total - prev.funcs_total
            notes = _diff_notes(prev, cur)
            changed = any(
                (
                    d_all != 0.0,
                    d_reach != 0.0,
                    d_code != 0.0,
                    d_data != 0.0,
                    d_funcs != 0.0,
                    cur.blobs_pct != prev.blobs_pct,
                    d_fm != 0,
                    d_ft != 0,
                    bool(notes),
                )
            )

        if changed:
            entries.append(
                HistoryEntry(
                    sha=sha,
                    short_sha=sha[:8],
                    date=date_iso[:10],
                    subject=subject.strip(),
                    all_pct=cur.all_pct,
                    reach_pct=cur.reach_pct,
                    code_pct=cur.code_pct,
                    data_pct=cur.data_pct,
                    funcs_pct=cur.funcs_pct,
                    blobs_pct=cur.blobs_pct,
                    delta_all_pct=d_all,
                    delta_reach_pct=d_reach,
                    delta_code_pct=d_code,
                    delta_data_pct=d_data,
                    delta_funcs_pct=d_funcs,
                    delta_blobs_pct=d_blobs,
                    funcs_matched=cur.funcs_matched,
                    funcs_total=cur.funcs_total,
                    delta_funcs_matched=d_fm,
                    delta_funcs_total=d_ft,
                    notes=notes,
                )
            )
            prev = cur

    return History(entries, unscored)


def format_signed(val: float) -> str:
    if val == 0.0:
        return "0.00%"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.2f}%"


def _cell(pct: float | None, delta: float | None) -> str:
    if pct is None:
        return "N/A"
    return f"{pct:.2f}%" if delta is None else f"{pct:.2f}% ({format_signed(delta)})"


def format_markdown(history: History) -> str:
    """Format history entries as a compact Markdown table, newest first."""
    lines = [
        "| Date | Commit | All | Reach | Code | Data | Functions | Blobs | Change |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for e in reversed(history.entries):
        desc = e.subject.replace("|", "/")
        if e.notes and e.notes != ["initial snapshot"]:
            desc = f"{desc} ({', '.join(e.notes)})"
        lines.append(
            f"| {e.date} | `{e.short_sha}` | {_cell(e.all_pct, e.delta_all_pct)} | "
            f"~{_cell(e.reach_pct, e.delta_reach_pct)} | {_cell(e.code_pct, e.delta_code_pct)} | "
            f"{_cell(e.data_pct, e.delta_data_pct)} | {_cell(e.funcs_pct, e.delta_funcs_pct)} | "
            f"{_cell(e.blobs_pct, e.delta_blobs_pct)} | {desc} |"
        )
    if history.unscored:
        lines.append(f"\n{history.unscored} earlier snapshots hold no container bytes and are not scored.")
    return "\n".join(lines)


def format_json(history: History) -> str:
    """Serialize the history as JSON."""
    return json.dumps(asdict(history), indent=2)
