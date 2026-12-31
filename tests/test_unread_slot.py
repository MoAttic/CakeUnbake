"""A slot tagged `@unread` is cleared only when the source and every ROM show that nothing touches it."""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from pathlib import Path

import pytest
import synth
from conftest import N64_CODE_BASE, PS2_RODATA, PS2_TEXT, Tree
from test_clean_exact import CLEAN_C, CLEAN_H, HEADER, SOURCE, build, graded_tree
from test_guard import write

from cakeunbake import plugin
from cakeunbake.guard import lint as guard
from cakeunbake.guard.cheats import clean_taints
from cakeunbake.guard.layout import Layouts, Unproven
from cakeunbake.guard.lint import lint
from cakeunbake.guard.source import strip
from cakeunbake.phase1.grade import grade
from cakeunbake.phase1.model import Symbol, Unit, write_symbols, write_units
from cakeunbake.project import load
from cakeunbake_n64 import plugin as n64

__all__ = ["graded_tree"]

PAD_RULE = "structure.header-pad-struct"
SLOT = "u8 unused[0x10]; /* @unread */"
HEADER_TEXT = CLEAN_H.replace("    s32 health;\n", f"    s32 health;\n    {SLOT}\n    s32 score;\n")
"""`speed` at 0, `health` at 4, the slot from 8 to 0x18, `score` at 0x18, 0x1C bytes in all."""
OBJECT = 0x80100000
OBJECT_PS2 = 0x00100200

A0, V0, V1, AT, GP_REGISTER, SP = 4, 2, 3, 1, 28, 29
JR_RA, NOP = 0x03E00008, 0


def lw(rt: int, offset: int, base: int) -> int:
    return 0x23 << 26 | base << 21 | rt << 16 | offset


def sw(rt: int, offset: int, base: int) -> int:
    return 0x2B << 26 | base << 21 | rt << 16 | offset


def addiu(rt: int, base: int, value: int) -> int:
    return 0x09 << 26 | base << 21 | rt << 16 | value


def lui(rt: int, value: int) -> int:
    return 0x0F << 26 | rt << 16 | value


def addu(rd: int, rs: int, rt: int) -> int:
    return rs << 21 | rt << 16 | rd << 11 | 0x21


CLEAN_CODE = [sw(V0, 4, A0), lw(V0, 0x18, A0), lw(V0, 8, SP), JR_RA]


def make(
    tree: Tree,
    header: str = HEADER_TEXT,
    source: str = CLEAN_C,
    update: list[int] = CLEAN_CODE,
    other: list[int] | None = None,
    objects: int = 0,
) -> Path:
    """The tree with all of its code mapped to source, and a ROM whose two functions hold these words."""
    build(tree, header, source)
    root = tree.root
    unit = SOURCE
    write_units(root / "versions" / "us", [Unit(unit, "main", N64_CODE_BASE, N64_CODE_BASE + 0x50, "code")])
    symbols = [Symbol("PlayerUpdate", N64_CODE_BASE, 4 * len(update), "func", unit)]
    if other:
        symbols.append(Symbol("Other", N64_CODE_BASE + 0x20, 4 * len(other), "func", unit))
    if objects:
        symbols.append(Symbol("g_player", OBJECT, objects, "data", unit))
    write_symbols(root / "versions" / "us", symbols)
    rom = bytearray(tree.dump.read_bytes())
    for at, words in ((0x1000, update), (0x1020, other or [])):
        rom[at : at + 4 * len(words)] = b"".join(w.to_bytes(4, "big") for w in words)
    tree.dump.write_bytes(bytes(rom))
    config = root / "cakeunbake.toml"
    config.write_text(config.read_text().replace(tree.digest, hashlib.sha1(rom, usedforsecurity=False).hexdigest()))
    return root


def findings(root: Path) -> list[str]:
    project = load(root)
    return [f.message for f in lint(project, plugin.load(project.console)).findings if f.rule == PAD_RULE]


def dirty(root: Path) -> dict[str, list[str]]:
    project = load(root)
    return clean_taints(root, SOURCE, project.include, guard.tree_cache(project))


def refused(root: Path, why: str) -> None:
    found = findings(root)
    assert len(found) == 1 and "@unread is refused" in found[0] and why in found[0], found
    assert dirty(root)["PlayerUpdate"].count(PAD_RULE) == 1


def test_a_proven_slot_is_no_finding_and_keeps_its_function_exact(graded_tree: Tree) -> None:
    root = make(graded_tree)
    assert findings(root) == []
    assert dirty(root) == {}
    project = load(root)
    rows = [{"name": "PlayerUpdate", "source": SOURCE, "state": "exact"}]
    assert grade(project, rows, guard.tree_cache(project))[0]["state"] == "exact"


def test_an_untagged_slot_stays_a_finding(graded_tree: Tree) -> None:
    root = make(graded_tree, HEADER_TEXT.replace(" /* @unread */", ""))
    assert len(findings(root)) == 1
    assert "@unread" not in findings(root)[0]
    assert dirty(root) == {"PlayerUpdate": [PAD_RULE]}


@pytest.mark.parametrize(
    "word", [lw(V0, 8, A0), sw(V0, 0x14, A0), addiu(V1, A0, 8), lw(V0, 6, A0)], ids=["read", "write", "address", "span"]
)
def test_an_instruction_at_the_slot_offset_refuses(graded_tree: Tree, word: int) -> None:
    refused(make(graded_tree, update=[word, JR_RA]), "PlayerUpdate has an access at offset 0x8")


def test_code_that_reaches_the_struct_through_a_field_is_checked(graded_tree: Tree) -> None:
    world = "typedef struct World {\n    Player *leader;\n} World;\n\nvoid PlayerUpdate"
    header = HEADER_TEXT.replace("void PlayerUpdate", world)
    source = CLEAN_C + "\nvoid Other(World *world) {\n    world->leader->health = 1;\n}\n"
    refused(make(graded_tree, header, source, other=[lw(V0, 8, A0), JR_RA]), "Other has an access")


def test_a_raw_pointer_callee_is_checked(graded_tree: Tree) -> None:
    source = CLEAN_C.replace("player->health = 3;", "Other(player);") + "\nvoid Other(void *bytes) {\n}\n"
    refused(make(graded_tree, source=source, other=[sw(0, 8, A0), JR_RA]), "Other has an access")


def test_a_function_no_map_holds_is_checked_through_its_callers(graded_tree: Tree) -> None:
    inline = "\nstatic inline void Heal(Player *player) {\n    player->health = 1;\n}\n"
    source = CLEAN_C.replace("/**", inline + "\n/**", 1).replace("player->health = 3;", "Heal(player);")
    assert findings(make(graded_tree, source=source)) == []


def test_a_function_with_no_code_and_no_caller_refuses(graded_tree: Tree) -> None:
    source = CLEAN_C + "\nvoid Lost(Player *player) {\n    player->health = 1;\n}\n"
    refused(make(graded_tree, source=source), "Lost can hold the struct")


@pytest.mark.parametrize(
    ("statement", "why"),
    [
        ("player->unused[0] = 3;", "code names unused"),
        ("((u8 *)player)[9] = 3;", "a byte cast of the type"),
        ("player->health = (s32)player;", "a byte cast of the type"),
    ],
)
def test_source_that_can_reach_the_slot_refuses(graded_tree: Tree, statement: str, why: str) -> None:
    refused(make(graded_tree, source=CLEAN_C.replace("player->health = 3;", statement)), why)


def test_an_indexed_array_before_the_slot_refuses(graded_tree: Tree) -> None:
    header = HEADER_TEXT.replace("s32 health;", "s32 health[2];")
    refused(make(graded_tree, header, CLEAN_C.replace("health = 3", "health[1] = 3")), "the array health")


@pytest.mark.parametrize(
    ("header", "why"),
    [
        (HEADER_TEXT.replace("f32 speed;", "Mystery speed;"), "the size of Mystery is not known"),
        (HEADER_TEXT.replace("f32 speed;", "s32 speed : 4;"), "a bitfield"),
        (HEADER_TEXT.replace(SLOT, "union {\n        " + SLOT + "\n    };"), "written inside another struct"),
    ],
)
def test_a_layout_that_is_not_certain_refuses(graded_tree: Tree, header: str, why: str) -> None:
    refused(make(graded_tree, header), why)


def test_a_missing_or_changed_dump_refuses(graded_tree: Tree) -> None:
    root = make(graded_tree)
    rom = graded_tree.dump.read_bytes()
    graded_tree.dump.write_bytes(rom[:-1] + bytes([rom[-1] ^ 1]))
    refused(root, "does not have its hash")
    graded_tree.dump.unlink()
    refused(root, "the dump is not here")


def test_nothing_is_cleared_while_code_is_still_assembly(graded_tree: Tree) -> None:
    root = make(graded_tree)
    write(root, "src/game/stub.c", 'INCLUDE_ASM("asm", func_80000500);\n', owned=False)
    refused(root, "still assembly")


GLOBAL = CLEAN_C + "\nPlayer g_player[2];\n"


def test_a_global_object_is_cleared_when_no_address_lands_in_its_slot(graded_tree: Tree) -> None:
    other = [lui(AT, 0x8010), lw(V0, 0x18, AT), lui(AT, 0x8010), lw(V0, 0x1C, AT), JR_RA]
    assert findings(make(graded_tree, source=GLOBAL, other=other, objects=0x38)) == []


@pytest.mark.parametrize(
    "other",
    [
        [lui(AT, 0x8010), lw(V0, 8, AT), JR_RA],
        [lui(AT, 0x8010), addu(AT, AT, V1), lw(V0, 0x24, AT), JR_RA],
        [lui(AT, 0x8010), addiu(V1, AT, 0), lw(V0, 0x14, V1), JR_RA],
    ],
    ids=["direct", "indexed", "through a formed address"],
)
def test_an_address_in_the_slot_of_an_object_refuses(graded_tree: Tree, other: list[int]) -> None:
    refused(make(graded_tree, source=GLOBAL, other=other, objects=0x38), "address in the slot of g_player")


@pytest.mark.parametrize(("size", "why"), [(0, "g_player has no symbol"), (0x30, "does not fit the layout")])
def test_an_object_the_map_cannot_place_refuses(graded_tree: Tree, size: int, why: str) -> None:
    refused(make(graded_tree, source=GLOBAL, objects=size), why)


def test_a_header_path_is_named_in_the_finding(graded_tree: Tree) -> None:
    root = make(graded_tree, update=[lw(V0, 8, A0), JR_RA])
    assert [f.path for f in lint(load(root), n64).findings if f.rule == PAD_RULE] == [HEADER]


def test_layout_follows_the_mips_rules() -> None:
    text = """
    #define COUNT 3
    typedef unsigned char Byte;
    typedef struct Vec { f32 x, y, z; } Vec;
    typedef struct Box {
        u8 flag;
        Vec at[COUNT - 1];
        u16 half;
        Byte tail[3];
        double wide;
        struct { s16 a; void (*done)(void); } inner;
        union { u8 raw[6]; u32 word; };
        char *name, last;
    } Box;
    """
    shape = Layouts([strip(text)], 4).shape("Box")
    assert [(f.name, f.offset, f.size) for f in shape.fields] == [
        ("flag", 0, 1),
        ("at", 4, 24),
        ("half", 28, 2),
        ("tail", 30, 3),
        ("wide", 40, 8),
        ("inner", 48, 8),
        ("raw", 56, 6),
        ("word", 56, 4),
        ("name", 64, 4),
        ("last", 68, 1),
    ]
    assert (shape.size, shape.align) == (72, 8)


@pytest.mark.parametrize(
    "text",
    [
        "typedef struct Box { u8 a[sizeof(int)]; } Box;",
        "typedef struct Box { u8 a __attribute__((aligned(8))); } Box;",
        "typedef struct Box {\n#if VERSION\n    u8 a;\n#endif\n} Box;",
        "typedef struct Box { u8 a; } Box;\ntypedef struct Box { u16 a; } Box;",
    ],
)
def test_layout_refuses_what_it_cannot_read(text: str) -> None:
    with pytest.raises(Unproven):
        Layouts([strip(text)], 4).shape("Box")


GP = OBJECT_PS2 + 0x1000
SERIAL = "SLUS_000.01"
STAMPED = HEADER_TEXT.replace("    s32 health;\n", "    s32 health;\n    long stamp;\n")
"""On PS2 a `long` takes 8 bytes: `stamp` at 8 and the slot from 0x10 to 0x20."""


def lq(rt: int, offset: int, base: int) -> int:
    return 0x1E << 26 | base << 21 | rt << 16 | offset


def sq(rt: int, offset: int, base: int) -> int:
    return 0x1F << 26 | base << 21 | rt << 16 | offset


def sqc2(rt: int, offset: int, base: int) -> int:
    return 0x3E << 26 | base << 21 | rt << 16 | offset


def from_gp(address: int) -> int:
    """The immediate that reaches an address from `$gp`."""
    return (address - GP) & 0xFFFF


def ee_program(update: tuple[int, ...], other: tuple[int, ...], gp: int | None) -> bytes:
    """A PS2 program whose two functions hold these words, with its `$gp` value when it names one."""
    text = bytearray(0x40)
    for at, words in ((0, update), (0x20, other)):
        text[at : at + 4 * len(words)] = synth.pack(list(words), little=True)
    loaded = synth.SHF_ALLOC
    sections = [
        synth.Sec(".text", flags=loaded | synth.SHF_EXEC, addr=PS2_TEXT, data=bytes(text), align=128),
        synth.Sec(".sbss", type=8, flags=loaded | synth.SHF_WRITE, addr=OBJECT_PS2, size=0x40, align=16),
    ]
    if gp is not None:
        record = struct.pack("<6I", 0, 0, 0, 0, 0, gp)
        sections.append(synth.Sec(".reginfo", type=0x70000006, flags=loaded, addr=PS2_RODATA, data=record))
    return synth.build_elf(synth.ElfSpec(little=True, entry=PS2_TEXT, sections=sections))


@dataclass(frozen=True)
class Ps2:
    """What a PS2 tree holds: the source, the words of its two functions, its object, `$gp` and the kind of dump."""

    header: str = HEADER_TEXT
    source: str = CLEAN_C
    update: tuple[int, ...] = tuple(CLEAN_CODE)
    other: tuple[int, ...] = (JR_RA,)
    objects: int = 0
    gp: int | None = GP
    disc: bool = True


def make_ps2(root: Path, given: Ps2) -> Tree:
    """A PS2 tree with all of its code mapped to source, and a dump that is a disc or the program alone."""
    elf = ee_program(given.update, given.other, given.gp)
    boot = f"BOOT2 = cdrom0:\\{SERIAL};1\r\n".encode()
    image = synth.iso({"SYSTEM.CNF": boot, SERIAL: elf}) if given.disc else elf
    tree = Tree(root, root / "roms" / "disc.iso", hashlib.sha256(elf).hexdigest())
    tree.dump.parent.mkdir(parents=True)
    tree.dump.write_bytes(image)
    lines = [
        "[project]",
        'name = "Synthetic2"',
        'console = "ps2"',
        "",
        "[scheme]",
        'functions = "PascalCase"',
        'files = "snake_case"',
        "",
        "[[version]]",
        'name = "us"',
        'dump = "roms/disc.iso"',
        f'program = "{SERIAL}"',
        f'hash = "{tree.digest}"',
    ]
    (root / "cakeunbake.toml").write_text("\n".join(lines) + "\n")
    build(tree, given.header, given.source)
    folder = root / "versions" / "us"
    write_units(folder, [Unit(SOURCE, ".text", PS2_TEXT, PS2_TEXT + 0x40, "code")])
    symbols = [
        Symbol("PlayerUpdate", PS2_TEXT, 4 * len(given.update), "func", SOURCE),
        Symbol("Other", PS2_TEXT + 0x20, 4 * len(given.other), "func", SOURCE),
    ]
    if given.objects:
        symbols.append(Symbol("g_player", OBJECT_PS2, given.objects, "data", SOURCE))
    write_symbols(folder, symbols)
    return tree


@pytest.mark.parametrize("disc", [True, False], ids=["disc", "program"])
def test_a_ps2_slot_no_code_reaches_is_cleared(tmp_path: Path, disc: bool) -> None:
    tree = make_ps2(tmp_path, Ps2(disc=disc))
    assert findings(tree.root) == []
    assert dirty(tree.root) == {}


@pytest.mark.parametrize(
    "word",
    [lw(V0, 8, A0), sw(V0, 0x14, A0), addiu(V1, A0, 8), lq(V0, 0, A0), sq(V0, 0, A0), sqc2(V0, 0x10, A0)],
    ids=["read", "write", "address", "quad load", "quad store", "vector store"],
)
def test_a_ps2_instruction_that_reaches_the_slot_refuses(tmp_path: Path, word: int) -> None:
    refused(make_ps2(tmp_path, Ps2(update=(word, JR_RA))).root, "PlayerUpdate has an access at offset 0x8")


def test_a_ps2_long_takes_eight_bytes(tmp_path: Path) -> None:
    refused(make_ps2(tmp_path / "hit", Ps2(STAMPED, update=(lw(V0, 0x1C, A0), JR_RA))).root, "access at offset 0x10")
    assert findings(make_ps2(tmp_path / "miss", Ps2(STAMPED, update=(lw(V0, 0xC, A0), JR_RA))).root) == []


@pytest.mark.parametrize("disc", [True, False], ids=["disc", "program"])
def test_a_ps2_program_without_its_hash_refuses(tmp_path: Path, disc: bool) -> None:
    tree = make_ps2(tmp_path, Ps2(disc=disc))
    tree.dump.write_bytes(tree.dump.read_bytes().replace(synth.pack(CLEAN_CODE, little=True), bytes(16)))
    refused(tree.root, "does not have its hash")


def test_the_hash_of_a_ps2_disc_is_not_the_hash_of_its_program(tmp_path: Path) -> None:
    tree = make_ps2(tmp_path, Ps2())
    config = tree.root / "cakeunbake.toml"
    disc = hashlib.sha256(tree.dump.read_bytes()).hexdigest()
    config.write_text(config.read_text().replace(tree.digest, disc))
    refused(tree.root, "does not have its hash")


def test_a_version_with_no_hash_refuses(tmp_path: Path) -> None:
    tree = make_ps2(tmp_path, Ps2())
    config = tree.root / "cakeunbake.toml"
    config.write_text(config.read_text().replace(f'hash = "{tree.digest}"\n', ""))
    refused(tree.root, "the version has no hash")


def test_a_function_outside_the_code_of_its_region_refuses(tmp_path: Path) -> None:
    tree = make_ps2(tmp_path, Ps2())
    folder = tree.root / "versions" / "us"
    write_units(folder, [Unit(SOURCE, ".vutext", PS2_TEXT, PS2_TEXT + 0x40, "code")])
    refused(tree.root, "is not in the region .vutext")


@pytest.mark.parametrize(
    "other",
    [
        [lui(AT, 0x10), lw(V0, 0x208, AT), JR_RA],
        [lw(V0, from_gp(OBJECT_PS2 + 8), GP_REGISTER), JR_RA],
        [addiu(V1, GP_REGISTER, from_gp(OBJECT_PS2)), lw(V0, 0x14, V1), JR_RA],
        [addu(AT, GP_REGISTER, V1), lw(V0, from_gp(OBJECT_PS2 + 0x24), AT), JR_RA],
        [lw(GP_REGISTER, 0, SP), lw(V0, from_gp(OBJECT_PS2 + 8), GP_REGISTER), JR_RA],
    ],
    ids=["absolute", "gp", "through a formed address", "indexed", "after gp is restored"],
)
def test_a_ps2_address_in_the_slot_of_an_object_refuses(tmp_path: Path, other: list[int]) -> None:
    tree = make_ps2(tmp_path, Ps2(source=GLOBAL, other=tuple(other), objects=0x38))
    refused(tree.root, "address in the slot of g_player")


def test_a_gp_address_outside_the_slot_is_cleared(tmp_path: Path) -> None:
    other = [lw(V0, from_gp(OBJECT_PS2 + 0x18), GP_REGISTER), JR_RA]
    assert findings(make_ps2(tmp_path, Ps2(source=GLOBAL, other=tuple(other), objects=0x38)).root) == []


def test_a_gp_access_with_no_gp_value_refuses(tmp_path: Path) -> None:
    other = [lw(V0, 0, GP_REGISTER), JR_RA]
    refused(
        make_ps2(tmp_path, Ps2(source=GLOBAL, other=tuple(other), objects=0x38, gp=None)).root, "names no $gp value"
    )


def test_a_function_with_no_size_refuses(tmp_path: Path) -> None:
    refused(make_ps2(tmp_path, Ps2(update=())).root, "PlayerUpdate has no size")
