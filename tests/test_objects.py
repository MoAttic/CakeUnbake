"""An object that a number or a second name points into is reached without its name."""

from __future__ import annotations

import pytest
from conftest import Tree
from test_clean_exact import graded_tree

from cakeunbake.guard.objects import Objects
from cakeunbake.phase1.model import Symbol, write_symbols
from cakeunbake.project import load

__all__ = ["graded_tree"]

AT = 0x80100000


@pytest.mark.parametrize(
    ("code", "size", "why"),
    [
        ("g_player.health = 1;", 0x38, ""),
        ("x = 0x80100038;", 0x38, ""),
        ("x = 0x80100010;", 0x38, "the number 0x80100010 is an address inside g_player"),
        ("x = 0x00100000;", 0x38, "the number 0x80100000 is an address inside g_player"),
        ("y = g_tail;", 0x38, "g_tail is a second name for bytes of g_player"),
        ("y = g_after;", 0x38, ""),
        ("g_player.health = 1;", 0, "g_player has no size"),
    ],
)
def test_what_points_into_an_object(graded_tree: Tree, code: str, size: int, why: str) -> None:
    symbols = [("g_player", AT, size), ("g_tail", AT + 0x30, 4), ("g_after", AT + 0x38, 4)]
    folder = graded_tree.root / "versions" / "us"
    write_symbols(folder, [Symbol(name, at, length, "data", "src/a.c") for name, at, length in symbols])
    found = Objects(load(graded_tree.root), [code]).stranger("g_player")
    assert why in found
    assert bool(found) == bool(why)
    assert "no symbols.tsv says where g_other lies" in Objects(load(graded_tree.root), [code]).stranger("g_other")
