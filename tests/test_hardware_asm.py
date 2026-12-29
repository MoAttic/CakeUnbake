from __future__ import annotations

import re
from pathlib import Path

import pytest

from cakeunbake.guard.cheats import TaintCache, c_hits, clean_taints, macros
from cakeunbake.guard.lint import hardware_asm
from cakeunbake.project import ProjectError

HARDWARE = frozenset({"sync", "sync.l", "sync.p", "mfc0", "cache"})


def rules(text: str) -> list[str]:
    return [hit.rule for hit in c_hits(text, hardware=HARDWARE)]


@pytest.mark.parametrize(
    "define",
    [
        '#define EE_SYNC() __asm__ volatile("sync")',
        '#define EE_SYNC_L() __asm__ __volatile__("sync.l");',
        '#define EE_SYNC_P asm("sync.p") /* pipeline */',
        '#define EE_STATUS(status) __asm__ volatile("mfc0 %0,$12" : "=r"(status))',
        '#define EE_CACHE(op, way, line) __asm__ volatile("cache %0,%1(%2)" : : "i"(op), "i"(way), "r"(line))',
    ],
)
def test_a_macro_of_one_listed_instruction_is_no_cheat(define: str) -> None:
    found = re.match(r"#define (\w+(?:\([^)]*\))?)", define)
    assert found
    name = found[1]
    assert rules(f"{define}\nvoid wait(void) {{\n    {name};\n}}\n") == []
    assert [m.asm for m in macros(define, HARDWARE)] == [False]


@pytest.mark.parametrize(
    "define",
    [
        '#define EE_NOP() __asm__ volatile("nop")',
        '#define EE_SYNC() __asm__ volatile("sync\\n\\tnop")',
        '#define EE_SYNC() __asm__ volatile("sync" : : : "memory")',
        '#define EE_SYNC() __asm__ volatile("sync"); __asm__ volatile("sync")',
        '#define EE_SYNC() __asm__ volatile("sync" "nop")',
        '#define EE_SYNC() do { __asm__ volatile("sync"); } while (0)',
        '#define EE_SYNC() \\\n    __asm__ volatile("sync")',
        '#define EE_SYNC(x) __asm__ volatile("sync")',
    ],
)
def test_any_other_assembly_macro_stays_a_cheat(define: str) -> None:
    text = f"{define}\nvoid wait(void) {{\n    EE_SYNC();\n    EE_NOP();\n}}\n"
    assert rules(text).count("cheat.inline-asm") >= 2


@pytest.mark.parametrize(
    "body",
    [
        '"mfc0 %0,$12" : "=r"(a) : "r"(b)',
        '"mfc0 %0,$12" : "=r"(a) : : "memory"',
        '"mfc0 %0,$12" : "+r"(a)',
        '"mfc0 %0,$12" : "=r"(a + 1)',
        '"mfc0 %0,$12" : "=r"(local)',
        '"mfc0 %0,$12; nop" : "=r"(a)',
        '"mfc0 %0,$12\\n\\tnop" : "=r"(a)',
        '"mfc0 %0,$12" "nop" : "=r"(a)',
        '"mfc0 %%0,$12" : "=r"(a)',
        '"mfc0 %0,$12 # nop" : "=r"(a)',
        '"mtc0 %0,$12" : : "r"(a)',
        '".set noreorder" : : "r"(a)',
        '"" : "=r"(a)',
    ],
)
def test_a_macro_that_does_more_than_its_instruction_stays_a_cheat(body: str) -> None:
    text = f"#define EE_READ(a) __asm__ volatile({body})\nvoid wait(void) {{\n    EE_READ(x);\n}}\n"
    assert rules(text) == ["cheat.inline-asm", "cheat.inline-asm"]


def test_a_listed_instruction_written_in_a_body_stays_a_cheat() -> None:
    assert rules('void wait(void) {\n    __asm__ volatile("sync");\n}\n') == ["cheat.inline-asm"]


def test_without_a_list_the_macro_is_a_cheat() -> None:
    text = '#define EE_SYNC() __asm__ volatile("sync")\nvoid wait(void) {\n    EE_SYNC();\n}\n'
    assert [hit.rule for hit in c_hits(text)] == ["cheat.inline-asm", "cheat.inline-asm"]


def test_grading_reads_the_list_through_an_included_header(tmp_path: Path) -> None:
    (tmp_path / "include").mkdir()
    (tmp_path / "include" / "eesync.h").write_text('#define EE_SYNC() __asm__ volatile("sync")\n')
    (tmp_path / "wait.c").write_text('#include "eesync.h"\nvoid wait(void) {\n    EE_SYNC();\n}\n')
    assert clean_taints(tmp_path, "wait.c", cache=TaintCache(hardware=HARDWARE)) == {}
    assert clean_taints(tmp_path, "wait.c", cache=TaintCache()) == {"wait": ["cheat.inline-asm"]}


class Guarded:
    def __init__(self, value: object) -> None:
        self.guard = {"hardware_asm": value}


@pytest.mark.parametrize("value", ["sync", [1], ["sync; nop"], ["li $2,0"], [""]])
def test_the_list_holds_bare_instruction_names(value: object) -> None:
    with pytest.raises(ProjectError, match="hardware_asm"):
        hardware_asm(Guarded(value))  # type: ignore[arg-type]
    assert hardware_asm(Guarded(["sync.l"])) == {"sync.l"}  # type: ignore[arg-type]
