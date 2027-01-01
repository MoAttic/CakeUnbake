"""The INCLUDE_ASM scaffolding definitions of include_asm.h are no cheat, and all other inline assembly still is."""

from __future__ import annotations

import pytest
from conftest import Tree
from test_clean_exact import CLEAN_C, CLEAN_H, build, graded_tree
from test_guard import write

from cakeunbake.guard.cheats import c_hits
from cakeunbake.guard.lint import lint
from cakeunbake.guard.scaffold import without_scaffold
from cakeunbake.project import load
from cakeunbake_n64 import plugin as n64

__all__ = ["graded_tree"]

ASM_RULE = "cheat.inline-asm"

PRE = r'#define INCLUDE_PRE ".ifndef _MACRO_INC_GUARD\n    .purgem glabel\n    .purgem dlabel\n    .endif\n"' + "\n"

SCAFFOLD = (
    PRE
    + r"""#define INCLUDE_ASM(SEG, NAME) \
    __asm__(INCLUDE_PRE ".section .text\n    .set noat\n    .set noreorder\n" \
            "    .include \"nonmatchings/" SEG "/" #NAME ".s\"\n" \
            "    .set reorder\n    .set at\n")
#define INCLUDE_RODATA(SEG, NAME) \
    __asm__(INCLUDE_PRE ".section .rodata." #NAME "\n    .include \"data/" SEG "/" #NAME ".s\"\n.section .text")
#define INCLUDE_DATA(SEG, NAME) \
    __asm__(INCLUDE_PRE ".section .data." #NAME "\n    .include \"data/" SEG "/" #NAME ".s\"\n.section .text")
#define INCLUDE_BSS(SEG, NAME, SIZE) \
    __asm__(".section .bss\n    .space " #SIZE "\n.section .text")
"""
)


def lines(text: str, name: str = "include_asm.h") -> list[int]:
    return [h.line for h in without_scaffold(text, c_hits(text), name) if h.rule == ASM_RULE]


def test_the_canonical_definitions_are_no_cheat() -> None:
    assert len(c_hits(SCAFFOLD)) == 4
    assert lines(SCAFFOLD) == []


def test_the_same_definitions_in_another_file_are_a_cheat() -> None:
    assert len(lines(SCAFFOLD, "macros.h")) == 4


@pytest.mark.parametrize(
    "define",
    [
        r'#define INCLUDE_ASM(SEG, NAME) __asm__("nop")',
        r'#define INCLUDE_ASM(SEG, NAME) __asm__(".include \"" SEG "/" #NAME ".s\"\nnop\n")',
        r'#define INCLUDE_ASM(SEG, NAME) __asm__(".include \"" SEG "/" #NAME ".s\"; nop")',
        r'#define INCLUDE_ASM(SEG, NAME) __asm__(".set noat; nop")',
        r'#define INCLUDE_ASM(SEG, NAME) __asm__(".word 0x03E00008")',
        r'#define INCLUDE_ASM(SEG, NAME) __asm__(".include \"hand/written.s\"")',
        r'#define INCLUDE_ASM(SEG, NAME) __asm__(SEG); __asm__("nop")',
        r'#define INCLUDE_ASM(SEG, NAME) __asm__(UNKNOWN ".set at")',
        r'#define INCLUDE_ASM(SEG, NAME) __asm__(".set at" : : "r"(SEG))',
        r'#define INCLUDE_ASM(SEG, NAME) __asm__("\x6eop")',
        r'#define INCLUDE_ASM(SEG, NAME) __asm__ volatile(".set at")',
        r'#define LOAD_STUB(SEG, NAME) __asm__(".set at")',
    ],
)
def test_a_definition_that_does_more_than_include_is_a_cheat(define: str) -> None:
    assert set(lines(define + "\n")) == {1}


def test_an_instruction_through_the_prefix_macro_is_a_cheat() -> None:
    assert len(lines(SCAFFOLD.replace(r".purgem dlabel\n", r".purgem dlabel\n    nop\n"))) == 3


def test_real_inline_assembly_beside_the_scaffolding_is_a_cheat() -> None:
    text = SCAFFOLD + 'static inline void halt(void) {\n    __asm__ volatile("break 1");\n}\n'
    assert lines(text) == [SCAFFOLD.count("\n") + 2]


def test_lint_flags_only_the_real_inline_assembly(graded_tree: Tree) -> None:
    build(graded_tree, CLEAN_H, CLEAN_C)
    write(graded_tree.root, "include/include_asm.h", SCAFFOLD, owned=False)
    write(graded_tree.root, "include/other_asm.h", '#define HALT() __asm__("break 1")\n', owned=False)
    found = [f.path for f in lint(load(graded_tree.root), n64).errors if f.rule == ASM_RULE]
    assert found == ["include/other_asm.h"]
