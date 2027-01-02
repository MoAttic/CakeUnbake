"""A function that nothing can enter is not what a pointer may hold, and any doubt keeps it one."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import Tree
from test_clean_exact import CLEAN_C, SOURCE, graded_tree
from test_guard import write
from test_unread_slot import cleared, make, refused

from cakeunbake.phase1.model import Symbol, read_symbols, read_units, write_symbols

__all__ = ["graded_tree"]

AT = 0x80000600
LOCAL = (("binding", "local"),)
CLOSE = "\nvoid Close(Player *p) {\n}\n"
FIRE = """
extern void (*g_hook)(u8 *);
u8 g_bytes[4];

void Fire(void) {
    g_hook(g_bytes);
}
"""
RUN = "\nvoid Run(void) {\n    Fire();\n}\n"
WHY = "Player"
"""Each refusal is of the pointers to `Player`: the bytes of the hook may reach `Close`."""
LISTED = (Symbol("Close", AT, 16, "func", SOURCE, LOCAL),)


def tree(graded: Tree, extra: str = "", symbols: tuple[Symbol, ...] = LISTED) -> Path:
    root = make(graded, source=CLEAN_C + CLOSE + FIRE + RUN + extra)
    for folder in (root / "versions").iterdir():
        write_symbols(folder, [*read_symbols(folder), *symbols])
    # The data units of the fixture get their sources, so that the tree holds all of its data.
    for table in (root / "versions").glob("*/units.tsv"):
        for unit in read_units(table.parent):
            if unit.kind != "code" and not (root / unit.path).is_file():
                write(root, unit.path, "", owned=False)
    return root


@pytest.mark.parametrize(
    "extra",
    ["", "\nvoid Close(Player *p);\n", "\n/* Close is dead */\n", "\nint Closer(void) {\n    return 0x80000610;\n}\n"],
    ids=["alone", "prototype", "comment", "number past its end"],
)
def test_a_function_that_nothing_names_or_holds_is_not_entered(graded_tree: Tree, extra: str) -> None:
    cleared(tree(graded_tree, extra))


def test_a_prototype_in_a_header_does_not_name_it(graded_tree: Tree) -> None:
    root = tree(graded_tree)
    write(root, "include/game/close.h", '#include "game/player.h"\n\nvoid Close(Player *p);\n', owned=False)
    cleared(root)


@pytest.mark.parametrize(
    "extra",
    [
        "\nvoid (*g_close)(Player *) = Close;\n",
        "\nvoid (*g_table[])(Player *) = {0, Close};\n",
        "\nvoid Keep(void) {\n    g_hook = (void (*)(u8 *))&Close;\n}\n",
        "\n#define CLOSER Close\n",
        '\nchar *g_name = "Close";\n',
        "\nint Where(void) {\n    return 0x80000600;\n}\n",
        "\nint Where(void) {\n    return 0x0000060C;\n}\n",
    ],
    ids=["address taken", "table", "cast address", "macro", "string", "number", "number without the high bit"],
)
def test_a_function_that_is_named_or_held_stays_a_target(graded_tree: Tree, extra: str) -> None:
    refused(tree(graded_tree, extra), WHY)


def test_a_table_in_another_unit_keeps_it_a_target(graded_tree: Tree) -> None:
    root = tree(graded_tree)
    table = '#include "game/player.h"\n\nextern void Close(Player *);\nvoid (*g_table[])(Player *) = {Close};\n'
    write(root, "src/game/table.c", table, owned=False)
    refused(root, WHY)


def test_assembly_that_names_it_keeps_it_a_target(graded_tree: Tree) -> None:
    root = tree(graded_tree)
    write(root, "src/game/table.s", ".word Close\n", owned=False)
    refused(root, WHY)


@pytest.mark.parametrize(
    "symbols",
    [
        (),
        (Symbol("Close", AT, 16, "func", SOURCE, (("binding", "global"),)),),
        (Symbol("Close", AT, 16, "func", SOURCE),),
        (*LISTED, Symbol("g_bytes", AT, 16, "func", SOURCE, LOCAL)),
    ],
    ids=["not listed", "exported", "binding not known", "second name"],
)
def test_a_symbol_that_may_be_reached_keeps_it_a_target(graded_tree: Tree, symbols: tuple[Symbol, ...]) -> None:
    refused(tree(graded_tree, symbols=symbols), WHY)


def test_data_without_source_keeps_it_a_target(graded_tree: Tree) -> None:
    root = tree(graded_tree)
    (root / "data" / "boot.s").unlink()
    refused(root, WHY)


def test_a_table_of_a_data_unit_outside_the_source_folder_keeps_it_a_target(graded_tree: Tree) -> None:
    root = tree(graded_tree)
    write(root, "data/boot.s", ".word Close\n", owned=False)
    refused(root, WHY)


def test_data_taken_from_assembly_keeps_it_a_target(graded_tree: Tree) -> None:
    root = tree(graded_tree)
    write(root, "src/game/table.c", '#include "asm/data/table.s"\n', owned=False)
    refused(root, WHY)
