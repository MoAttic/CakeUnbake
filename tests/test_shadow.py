"""Assembler macros outside a function body: the functions they reach count fuzzy, and no other function does."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import N64_UNMATCHED, Row, Tree, run, seed_n64_build, seed_n64_map

from cakeunbake.guard.cheats import clean_taints

ASM_RULE = "cheat.inline-asm"
SOURCE = "src/game/player.c"
ROWS: list[Row] = [("PlayerUpdate", 0x80000400, 32, "game/player.c", "exact", 1.0, SOURCE), *N64_UNMATCHED[1:]]

BEFORE = "void Before(int *p) {\n    *p = 1;\n}\n\n"
FIRST = "/**\n * First.\n */\nvoid First(int *p) {\n    *p = 2;\n}\n\n"
SECOND = "void Second(int *p) {\n    *p = 3;\n}\n\n"
LAST = "void Last(int *p) {\n    *p = 4;\n}\n"

ONE_SHOT = '__asm__(".macro sw reg,slot\\n.purgem sw\\n"\n        "sw \\\\reg,\\\\slot\\nnop\\n.endm");\n'
STANDING = '__asm__(".macro nop\\n.endm");\n\n'
PURGE_NOP = '__asm__(".purgem nop");\n'
HOLD = (
    "#define HOLD(op, name) \\\n"
    '    ".macro " #op " " #name ":vararg\\n.purgem " #op "\\n" #op " \\\\" #name "\\n.endm\\n"\n'
)
SLOTS = (
    "#define SLOTS(map) \\\n"
    '    __asm__(".macro slots op\\n.macro \\\\op reg,addr\\n.purgem \\\\op\\n" map \\\n'
    '            "\\\\op \\\\reg,\\\\addr\\nslots \\\\op\\n.endm\\n.endm\\nslots sw")\n'
    '#define END_SLOTS __asm__(".purgem sw\\n.purgem slots")\n'
)
SLOT_MAP = '".ifc \\\\addr,8($sp)\\n\\\\op \\\\reg,12($sp)\\nslots \\\\op\\n.exitm\\n.endif\\n"'


def reached(root: Path, text: str, header: str = "") -> list[str]:
    """The functions of a source with this text that a cheat touches."""
    (root / "include").mkdir(exist_ok=True)
    (root / "include" / "pins.h").write_text(header)
    (root / "a.c").write_text(text)
    taints = clean_taints(root, "a.c")
    assert all(rules == [ASM_RULE] for rules in taints.values())
    return list(taints)


def test_a_macro_that_purges_itself_reaches_the_next_function_only(tmp_path: Path) -> None:
    assert reached(tmp_path, BEFORE + ONE_SHOT + FIRST + SECOND) == ["First"]


def test_a_conditional_macro_block_reaches_the_function_below_it(tmp_path: Path) -> None:
    assert reached(tmp_path, BEFORE + "#ifdef VERSION_EU\n" + ONE_SHOT + "#endif\n" + FIRST + SECOND) == ["First"]


def test_a_standing_macro_reaches_every_function_up_to_its_purge(tmp_path: Path) -> None:
    text = BEFORE + STANDING + FIRST + SECOND + PURGE_NOP + LAST
    assert reached(tmp_path, text) == ["First", "Second"]


def test_a_standing_macro_with_no_purge_reaches_the_end_of_the_file(tmp_path: Path) -> None:
    assert reached(tmp_path, BEFORE + STANDING + FIRST + SECOND + LAST) == ["First", "Second", "Last"]


def test_a_macro_purged_before_the_next_function_reaches_none(tmp_path: Path) -> None:
    assert reached(tmp_path, STANDING + PURGE_NOP + FIRST) == []


def test_a_macro_built_by_a_c_macro_from_its_argument_is_read(tmp_path: Path) -> None:
    assert reached(tmp_path, HOLD + BEFORE + "__asm__(HOLD(sw, held) HOLD(lw, kept));\n" + FIRST + SECOND) == ["First"]
    # The same text over a name the compiler never emits touches nothing.
    assert reached(tmp_path, HOLD + "__asm__(HOLD(glabel, held));\n" + FIRST) == []


def test_a_helper_that_arms_a_macro_again_reaches_up_to_its_own_purge(tmp_path: Path) -> None:
    text = SLOTS + BEFORE + f"SLOTS({SLOT_MAP});\n" + FIRST + SECOND + "END_SLOTS;\n" + LAST
    assert reached(tmp_path, text) == ["First", "Second"]


def test_an_inline_helper_does_not_use_up_a_macro(tmp_path: Path) -> None:
    helper = "static inline int Twice(int a) {\n    return a * 2;\n}\n\n"
    assert reached(tmp_path, ONE_SHOT + helper + FIRST + SECOND) == ["Twice", "First"]


def test_a_macro_of_an_included_header_starts_at_the_include(tmp_path: Path) -> None:
    text = BEFORE + '#include "pins.h"\n' + FIRST + SECOND
    assert reached(tmp_path, text, STANDING) == ["First", "Second"]
    assert reached(tmp_path, text, "#define PIN " + ONE_SHOT.replace("\n     ", "\\\n     ")) == []
    pinned = BEFORE + '#include "pins.h"\n' + FIRST + "PIN;\n" + SECOND
    assert reached(tmp_path, pinned, "#define PIN " + ONE_SHOT.replace("\n     ", "\\\n     ").replace(";", "")) == [
        "Second"
    ]


@pytest.mark.parametrize(
    "statement",
    [
        '__asm__(".macro glabel name\\n.globl \\\\name\\n\\\\name:\\n.endm");\n',
        '__asm__(".include \\"macro.inc\\"");\n',
        '__asm__(".set limit, table - 8");\n',
        'extern int counter __asm__("count.134");\n',
        '/* __asm__(".macro sw reg\\n.endm"); */\n',
        'const char *text = ".macro sw reg\\n.endm";\n',
    ],
)
def test_a_statement_that_covers_no_instruction_reaches_nothing(tmp_path: Path, statement: str) -> None:
    assert reached(tmp_path, statement + FIRST) == []


@pytest.fixture
def graded_tree(n64_tree: Tree) -> Tree:
    assert run(n64_tree, "dig") == 0
    seed_n64_map(n64_tree)
    seed_n64_build(n64_tree, ROWS)
    return n64_tree


def test_the_report_counts_the_reached_function_fuzzy_and_exact_again_without_the_macro(graded_tree: Tree) -> None:
    source = graded_tree.root / SOURCE
    source.parent.mkdir(parents=True, exist_ok=True)
    plain = "/**\n * Updates the player.\n */\nvoid PlayerUpdate(int *health) {\n    *health = 3;\n}\n"
    for text, exact, fuzzy in ((ONE_SHOT + plain, 0, 1), (plain, 1, 0)):
        source.write_text(text)
        assert run(graded_tree, "report") == 0
        functions = json.loads((graded_tree.root / "progress.json").read_text())["carts"][0]["functions"]
        assert (functions["exact"], functions["fuzzy"]) == (exact, fuzzy)
        percent = json.loads((graded_tree.root / "docs" / "Artifacts" / "map-us.json").read_text())["fns"][0][3]
        assert (percent == 100.0) is (exact == 1)
        assert percent >= 99.0
