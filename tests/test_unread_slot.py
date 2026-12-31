"""A range tagged `@unread` is cleared only when the C source of the whole tree shows that nothing reaches it."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from conftest import Tree
from test_clean_exact import CLEAN_C, CLEAN_H, HEADER, SOURCE, build, graded_tree
from test_guard import write

from cakeunbake.guard import lint as guard
from cakeunbake.guard.cheats import clean_taints, pad_access_hits, pad_struct_hits
from cakeunbake.guard.lint import lint
from cakeunbake.phase1.grade import grade
from cakeunbake.phase1.model import Symbol, read_symbols, write_symbols
from cakeunbake.project import load
from cakeunbake_n64 import plugin as n64

__all__ = ["graded_tree"]

PAD_RULE = "structure.header-pad-struct"
SLOT = "u8 unread8[0x10]; /* @unread */"
HEADER_TEXT = CLEAN_H.replace("    s32 health;\n", f"    s32 health;\n    {SLOT}\n    s32 score;\n")
"""`speed` at 0, `health` at 4, the range from 8 to 0x18, `score` at 0x18, 0x1C bytes in all."""
USE = "player->health = 3;"
OBJECT = 0x80100000
"""Where the one global `Player` lies, so that it is known what each pointer holds."""
DUMPS = pytest.mark.parametrize("dumped", [True, False], ids=["dump present", "dump absent"])
"""A checkout with its ROM dump, and a CI checkout without one. The proof reads no dump, so both judge the same."""


def make(tree: Tree, header: str = HEADER_TEXT, source: str = CLEAN_C, dumped: bool = False) -> Path:
    """The tree with all of its code mapped to source, with its dump only when `dumped`."""
    build(tree, header, source)
    for table in (tree.root / "versions").glob("*/units.tsv"):
        table.write_text(re.sub(r"(?m)^unmapped/[^\t]*", SOURCE, table.read_text()))
    main = '#include "game/player.h"\n\nPlayer g_player;\n\nvoid Main(void) {\n    PlayerUpdate(&g_player);\n}\n'
    write(tree.root, "src/game/main.c", main, owned=False)
    for folder in (tree.root / "versions").iterdir():
        write_symbols(folder, [*read_symbols(folder), Symbol("g_player", OBJECT, 0x40, "data", SOURCE)])
    if not dumped:
        tree.dump.unlink()
    return tree.root


def slot(field: str) -> str:
    return HEADER_TEXT.replace(SLOT, field)


def findings(root: Path) -> list[str]:
    return [f"{f.path}: {f.message}" for f in lint(load(root), n64).findings if f.rule == PAD_RULE]


def dirty(root: Path) -> dict[str, list[str]]:
    project = load(root)
    return clean_taints(root, SOURCE, project.include, guard.tree_cache(project))


def cleared(root: Path) -> None:
    assert findings(root) == []
    assert dirty(root) == {}


def refused(root: Path, why: str) -> None:
    found = findings(root)
    assert len(found) == 1, found
    assert found[0].startswith(HEADER)
    assert "@unread is refused" in found[0]
    assert why in found[0], found
    assert dirty(root)["PlayerUpdate"].count(PAD_RULE) == 1


@DUMPS
def test_a_proven_range_is_no_finding_and_keeps_its_function_exact(graded_tree: Tree, dumped: bool) -> None:
    root = make(graded_tree, dumped=dumped)
    assert graded_tree.dump.exists() is dumped
    cleared(root)
    project = load(root)
    rows = [{"name": "PlayerUpdate", "source": SOURCE, "state": "exact"}]
    assert grade(project, rows, guard.tree_cache(project))[0]["state"] == "exact"


def test_another_struct_with_a_field_at_the_same_offset_does_not_refuse(graded_tree: Tree) -> None:
    door = "typedef struct Door {\n    s32 keys[8];\n} Door;\n\nvoid PlayerUpdate"
    source = CLEAN_C + "\nvoid Open(Door *door) {\n    door->keys[2] = 1;\n    door->keys[3] = 1;\n}\n"
    cleared(make(graded_tree, HEADER_TEXT.replace("void PlayerUpdate", door), source))


@DUMPS
def test_an_untagged_range_stays_a_finding(graded_tree: Tree, dumped: bool) -> None:
    root = make(graded_tree, HEADER_TEXT.replace(" /* @unread */", ""), dumped=dumped)
    assert len(findings(root)) == 1
    assert "@unread" not in findings(root)[0]
    assert dirty(root) == {"PlayerUpdate": [PAD_RULE]}


@pytest.mark.parametrize(
    "field",
    [
        "/** @unread No code of any edition reaches these bytes. */\n    u8 unread8[0x10];",
        "// @unread\n    u8 unread8[16];",
        "u8 unread8[4], unreadC[0xC]; /* @unread */",
        "s32 lives; u8 unreadC[0xC]; /* @unread */",
        "u32 mode : 8; u32 unread9 : 24; /* @unread */\n    s32 more[3];",
        "u32 mode : 3; u32 unread8_3 : 29; /* @unread */\n    s32 more[3];",
    ],
    ids=["above", "line comment", "two ranges", "beside a field", "bitfield", "bitfield inside a byte"],
)
def test_other_ways_to_write_a_range_are_cleared(graded_tree: Tree, field: str) -> None:
    source = CLEAN_C.replace(USE, USE + "\n    player->LIVES = 1;")
    name = next((n for n in ("lives", "mode") if n in field), "health")
    cleared(make(graded_tree, slot(field), source.replace("LIVES", name)))


@pytest.mark.parametrize(
    ("field", "why"),
    [
        ("u8 unused8[0x10]; /* @unread */", "call it unread8"),
        ("u8 pad8[0x10]; /* @unread */", "call it unread8"),
        ("u8 appearance[0x10]; /* @unread */", "call it unread8"),
        ("u8 unreadC[0x10]; /* @unread */", "call it unread8"),
        ("u32 mode : 3; u32 unread8 : 29; /* @unread */", "call it unread8_3"),
        ("union {\n        " + SLOT + "\n    };", "written inside another struct"),
        ("Mystery odd;\n    u8 unread8[4]; /* @unread */", "the size of Mystery is not known"),
    ],
)
def test_a_range_with_another_name_or_no_sure_offset_refuses(graded_tree: Tree, field: str, why: str) -> None:
    source = CLEAN_C.replace(USE, USE + "\n    player->mode = 1;") if "mode" in field else CLEAN_C
    refused(make(graded_tree, slot(field), source), why)


def test_one_bad_range_refuses_every_range_of_its_line(graded_tree: Tree) -> None:
    found = findings(make(graded_tree, slot("u8 unread8[4], unread10[0xC]; /* @unread */")))
    assert len(found) == 2
    assert all("call it unreadC" in one for one in found)


@DUMPS
@pytest.mark.parametrize("field", ["s32 lives; /* @unread */", "u8 unread8[4]; /* @unread */"])
def test_a_tag_on_a_field_that_code_touches_refuses(graded_tree: Tree, field: str, dumped: bool) -> None:
    name = "lives" if "lives" in field else "unread8[1]"
    source = CLEAN_C.replace(USE, f"player->{name} = 3;")
    refused(make(graded_tree, slot(field), source, dumped), "code names ")


def test_code_that_names_a_range_is_dirty_by_itself() -> None:
    source = "void Run(Box *box) {\n    box->unread1C[0] = 1;\n    box->unreadMessages = 1;\n}\n"
    assert [(h.rule, h.line) for h in pad_access_hits(source)] == [("style.pad-access", 2)]
    assert len(pad_struct_hits("struct Box { u8 unread8[4]; };\n")) == 1
    assert pad_struct_hits("struct Box { u8 unreadMail[4]; };\n") == []


@pytest.mark.parametrize("missing", ["include_asm", "unmapped", "map"])
def test_nothing_is_cleared_while_code_is_still_assembly(graded_tree: Tree, missing: str) -> None:
    root = make(graded_tree)
    units = next((root / "versions").glob("*/units.tsv"))
    if missing == "include_asm":
        write(root, "src/game/stub.c", 'INCLUDE_ASM("asm", func_80000500);\n', owned=False)
    elif missing == "unmapped":
        units.write_text(units.read_text().replace("src/", "unmapped/", 1))
    else:
        units.unlink()
    refused(root, "still assembly")


def test_a_unit_outside_the_source_folder_is_read_too(graded_tree: Tree) -> None:
    root = make(graded_tree)
    units = next((root / "versions").glob("*/units.tsv"))
    row = "sdk/pad.c\tmain\t0x80010000\t0x80010010\tcode\n"
    units.write_text(units.read_text() + row)
    refused(root, "the source of the code unit sdk/pad.c is not here")
    (root / "sdk").mkdir()
    (root / "sdk" / "pad.h").write_text("#define RAW(p) ((u8 *)(p))\n")
    source = '#include "pad.h"\n#include "game/player.h"\nu8 PadRead(Player *p) {\n    return RAW(p)[9];\n}\n'
    source += "u8 PadTest(void) {\n    extern Player g_player;\n    return PadRead(&g_player);\n}\n"
    (root / "sdk" / "pad.c").write_text(source)
    refused(root, "a byte cast of Player stands at sdk/pad.c")
    (root / "sdk" / "pad.c").write_text(source.replace("RAW(p)[9]", "p->health"))
    cleared(root)


def test_a_cast_in_another_file_refuses(graded_tree: Tree) -> None:
    root = make(graded_tree)
    write(root, "src/game/dump.c", '#include "game/player.h"\n\nu8 Peek(Player *p) {\n    return ((u8 *)p)[9];\n}\n')
    refused(root, "a byte cast of Player stands at src/game/dump.c")


def test_a_struct_defined_twice_refuses(graded_tree: Tree) -> None:
    root = make(graded_tree)
    write(root, "src/game/twin.c", "typedef struct Player {\n    s32 other[7];\n} Player;\n", owned=False)
    assert any("defined" in one for one in findings(root))
