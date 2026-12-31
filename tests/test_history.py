"""Tests for cakeunbake.phase1.history signed delta and denominator tracking."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fake_git import git, repositories  # noqa: F401

from cakeunbake.phase1.history import extract_history, format_json, format_markdown, parse_progress

pytestmark = pytest.mark.usefixtures("repositories")


def _cart(code_m: int, code_t: int, funcs_m: int, funcs_t: int, blobs: int = 4000) -> dict[str, object]:
    return {
        "version": "us",
        "code": {"exact": code_m, "fuzzy": 0, "total": code_t},
        "data": {"exact": 500, "fuzzy": 0, "total": 1000},
        "blobs": {"decoded": blobs, "estimate": 0, "total": blobs},
        "container": {"total": 4096},
        "functions": {"exact": funcs_m, "fuzzy": 0, "total": funcs_t},
    }


def _progress(code_m: int, code_t: int, funcs_m: int, funcs_t: int) -> dict[str, object]:
    return {"schema": 2, "carts": [_cart(code_m, code_t, funcs_m, funcs_t)]}


def test_extract_history_tracks_gains_and_denominator_drops(tmp_path: Path) -> None:
    git(tmp_path, "init")

    pj = tmp_path / "progress.json"
    pj.write_text(json.dumps(_progress(500, 1000, 50, 100)), encoding="utf-8")
    git(tmp_path, "add", "progress.json")
    git(tmp_path, "commit", "-m", "chore: initial baseline")

    # Matching gain (+)
    pj.write_text(json.dumps(_progress(750, 1000, 75, 100)), encoding="utf-8")
    git(tmp_path, "commit", "-am", "feat: match 25 functions")

    # No-op progress commit should be skipped
    (tmp_path / "progress.json").write_text(json.dumps(_progress(750, 1000, 75, 100), indent=2), encoding="utf-8")
    git(tmp_path, "commit", "-am", "chore: reformat progress json")

    # Discovery drop (-): overlay adds 50 new functions and 500 code bytes
    pj.write_text(json.dumps(_progress(750, 1500, 75, 150)), encoding="utf-8")
    git(tmp_path, "commit", "-am", "feat: discover overlay functions")

    history = extract_history(tmp_path)
    entries = history.entries
    assert len(entries) == 3
    assert history.unscored == 0
    assert entries[0].all_pct == 54.0
    assert entries[1].delta_all_pct == 20.0
    assert entries[0].notes == ["initial snapshot"]
    assert entries[1].delta_code_pct == 25.0
    assert entries[1].delta_funcs_pct == 25.0
    assert entries[2].delta_code_pct == -25.0
    assert entries[2].delta_funcs_pct == -25.0
    assert "funcs total 100 to 150" in entries[2].notes
    assert "code total 1,000 to 1,500" in entries[2].notes

    md = format_markdown(history)
    assert "-25.00%" in md
    assert "+25.00%" in md
    parsed = json.loads(format_json(history))
    assert len(parsed["entries"]) == 3


def test_snapshots_without_container_bytes_are_not_scored(tmp_path: Path) -> None:
    git(tmp_path, "init")
    pj = tmp_path / "progress.json"
    old = _cart(500, 1000, 1, 2)
    del old["container"]
    pj.write_text(json.dumps({"schema": 2, "carts": [old]}), encoding="utf-8")
    git(tmp_path, "add", "progress.json")
    git(tmp_path, "commit", "-m", "feat: before the buckets")
    pj.write_text(json.dumps({"schema": 2, "carts": [_cart(500, 1000, 1, 2, blobs=0)]}), encoding="utf-8")
    git(tmp_path, "commit", "-am", "feat: four buckets")
    history = extract_history(tmp_path)
    assert history.unscored == 1
    [entry] = history.entries
    assert entry.all_pct == 50.0
    assert entry.blobs_pct == 100.0
    table = format_markdown(history)
    assert "| 100.00% (+100.00%) |" in table
    assert "1 earlier snapshots hold no container bytes" in table


def test_versions_average_equally_and_reach_stands_beside() -> None:
    small = _cart(100, 100, 1, 1, blobs=0)
    large = _cart(0, 10**6, 0, 1, blobs=0)
    large["code"] = {"exact": 0, "fuzzy": 10**6, "total": 10**6}
    got = parse_progress({"schema": 2, "carts": [small, large]})
    assert got is not None
    # (80 + 6) / 92 and 6 / 92, then (80 + 6) / 92 for both in reach.
    assert (got.all_pct, got.reach_pct) == (50.0, 93.47)
