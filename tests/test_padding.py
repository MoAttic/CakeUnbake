"""Alignment padding moves from code and data to the container, and every byte without a full proof stays."""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import pytest
import synth
from conftest import (
    N64_CODE_BASE,
    PS2_TEXT,
    Row,
    Tree,
    n64_code,
    n64_data,
    seed_n64_build,
    seed_n64_map,
    seed_ps2_build,
    seed_ps2_map,
)
from conftest import run as run_n64
from test_linked import GAME, elf, go, link

from cakeunbake.binary.mips import has_delay_slot
from cakeunbake.guard.readme import _cart_problems
from cakeunbake.phase1.bars import linking_row
from cakeunbake.phase1.load import load_program
from cakeunbake.phase1.model import Symbol, read_symbols, write_symbols
from cakeunbake.phase1.padding import ImagePadding, Known, Objects, Padding, container_bucket, region_padding
from cakeunbake.phase1.report import measure
from cakeunbake.phase1.weighted import version_score
from cakeunbake.plugin import TAIL_RUN, ConsolePlugin, tail_start
from cakeunbake.program import Program, Region
from cakeunbake.project import load
from cakeunbake_n64 import plugin as n64
from cakeunbake_ps2 import plugin as ps2

BASE = 0x80000400
CODE = Region("main", 0x1000, BASE, 0x20, code=True)
DATA = Region("rodata", 0x2000, BASE, 0x20, code=False)
ADDIU = b"\x24\x02\x00\x07"
JR_RA = b"\x03\xe0\x00\x08"
FIRST, SECOND = (BASE, BASE + 0xC), (BASE + 0x10, BASE + 0x20)
HOLE = (BASE + 0xC, BASE + 0x10)
MAP = Objects(text=[FIRST, SECOND])
RESIDUE = b"text"


def body(hole: bytes, before: bytes = ADDIU) -> bytes:
    """A region of 0x20 bytes whose hole ends at 0x10."""
    head = 0x10 - len(hole)
    return (ADDIU * 4)[: head - 4] + before + hole + ADDIU * 4


def known(objects: Objects | None = None, **changes: list[tuple[int, int]]) -> Known:
    spans = {"matched": [FIRST, SECOND], "exact": [], "claimed": [], **changes}
    return Known(spans["matched"], spans["exact"], spans["claimed"], objects or Objects())


def found(data: bytes, facts: Known, region: Region = CODE) -> Padding:
    return region_padding(region, data, facts, little=False)


@pytest.mark.parametrize("fill", [b"\x00", b"\xff"])
def test_uniform_fill_between_matched_functions_is_alignment(fill: bytes) -> None:
    assert found(body(fill * 4), known()) == Padding(alignment=[HOLE])


@pytest.mark.parametrize("hole", [b"\x00\x00\x00\x01", b"\x01\x00\x00\x00", b"\x00\x00\xff\xff", ADDIU, RESIDUE])
def test_other_bytes_without_a_link_map_stay_in_code(hole: bytes) -> None:
    assert found(body(hole), known()).total == 0


def test_other_bytes_between_two_linked_objects_are_slack() -> None:
    assert found(body(RESIDUE), known(MAP)) == Padding(slack=[HOLE])


def test_other_bytes_inside_an_object_stay_in_code() -> None:
    whole = Objects(text=[(BASE, BASE + 0x20)])
    assert found(body(RESIDUE), known(whole)).total == 0
    assert found(body(bytes(4)), known(whole)).alignment == [HOLE]


def test_the_zero_tail_of_an_object_counts_beside_the_slack_behind_it() -> None:
    first = (BASE, BASE + 8)
    objects = Objects(text=[(BASE, BASE + 0xC), SECOND])
    facts = known(objects, matched=[first, SECOND])
    assert found(body(bytes(4) + RESIDUE), facts) == Padding([(BASE + 8, BASE + 0xC)], [HOLE])
    assert found(body(b"\x00\x00\x00\x01" + RESIDUE), facts).total == 0


@pytest.mark.parametrize("objects", [Objects(), MAP])
def test_a_label_or_a_symbol_in_the_hole_keeps_it(objects: Objects) -> None:
    assert found(body(bytes(4)), known(objects, claimed=[(HOLE[0], HOLE[0])])).total == 0
    assert found(body(bytes(4)), known(objects, claimed=[HOLE])).total == 0
    named = dataclasses.replace(objects, labels=[HOLE[0] + 2])
    assert found(body(bytes(4)), known(named)).total == 0
    edge = dataclasses.replace(objects, labels=[HOLE[1]])
    assert found(body(bytes(4)), known(edge)).alignment == [HOLE]


def test_a_hole_as_long_as_its_alignment_stays() -> None:
    region = Region("main", 0, BASE, 0x40, code=True)
    rest = ADDIU * 4
    for end, length, total in ((0x20, 0x10, 0), (0x20, 0xC, 0xC), (0x18, 8, 0), (0x18, 4, 4), (0x14, 4, 0)):
        start = end - length
        data = (rest * 4)[:start] + bytes(length) + (rest * 4)[end:]
        facts = known(matched=[(BASE, BASE + start), (BASE + end, BASE + 0x40)])
        assert found(data, facts, region).total == total, (end, length)


def test_a_hole_beside_an_unmatched_function_stays() -> None:
    assert found(body(bytes(4)), known(matched=[FIRST], claimed=[SECOND])).total == 0
    assert found(body(bytes(4)), known(matched=[SECOND], claimed=[FIRST])).total == 0
    assert found(body(bytes(4)), known(matched=[SECOND])).total == 0


def test_the_delay_slot_of_a_jump_is_code() -> None:
    assert found(body(bytes(4), before=JR_RA), known()).total == 0
    assert found(body(bytes(4), before=JR_RA), known(MAP)).total == 0
    jumps = (0x03E00008, 0x0040F809, 0x0C000100, 0x08000100, 0x10400003, 0x04110002)
    assert all(has_delay_slot(word) for word in jumps)
    assert not any(has_delay_slot(word) for word in (0, 0x24020007, 0x8FBF0014, 0x00851021))


def test_the_tail_of_a_region_counts_only_behind_a_match() -> None:
    data = ADDIU * 5 + bytes(12)
    tail = (BASE + 0x14, BASE + 0x20)
    assert found(data, known(matched=[(BASE, tail[0])])).alignment == [tail]
    assert found(data, known(matched=[])).total == 0


def test_a_data_hole_needs_exact_data_on_both_sides() -> None:
    zero = body(bytes(4))
    facts = known(matched=[], exact=[FIRST, SECOND])
    assert found(zero, facts, DATA).alignment == [HOLE]
    assert found(zero, dataclasses.replace(facts, exact=[FIRST]), DATA).total == 0
    unit = dataclasses.replace(facts, claimed=[(BASE, BASE + 0x20)])
    assert found(zero, unit, DATA).total == 0
    assert found(body(RESIDUE), facts, DATA).total == 0
    linked = dataclasses.replace(facts, objects=Objects(other=[FIRST, SECOND]))
    assert found(body(RESIDUE), linked, DATA).slack == [HOLE]


def test_a_table_in_the_code_region_keeps_its_bytes() -> None:
    table = (BASE + 8, BASE + 0xC)
    objects = Objects(text=[(BASE, BASE + 8), SECOND], other=[table])
    facts = known(objects, matched=[(BASE, BASE + 8), SECOND])
    assert found(body(RESIDUE), facts) == Padding(slack=[HOLE])
    assert found(ADDIU * 2 + bytes(8) + ADDIU * 4, facts).alignment == [HOLE]


def report(tree: Tree, plugin: ConsolePlugin, change: dict[int, bytes] | None = None) -> tuple[dict[str, Any], Program]:
    """The cart of a synthetic tree whose image has some bytes changed by file offset."""
    project = load(tree.root)
    program = load_program(plugin, project.versions[0])
    image = bytearray(program.data)
    for at, new in (change or {}).items():
        image[at : at + len(new)] = new
    program = dataclasses.replace(program, data=bytes(image))
    return measure(project, plugin, project.versions[0], program).cart, program


def n64_rows(last: str = "exact") -> list[Row]:
    unit = "unmapped/main_80000400.s"
    spans = ((0x400, 32, "exact"), (0x420, 12, "fuzzy"), (0x430, 12, "exact"), (0x440, 12, last))
    return [(f"f{at:x}", 0x80000000 + at, size, unit, state, 0.9, "") for at, size, state in spans]


def whole(cart: dict[str, Any]) -> bool:
    return bool(sum(cart[k]["total"] for k in ("code", "data", "blobs", "container")) == cart["rom_size"])


def test_an_n64_report_reaches_the_whole_code_once_every_function_matches(n64_tree: Tree) -> None:
    assert run_n64(n64_tree, "dig") == 0
    seed_n64_map(n64_tree)
    seed_n64_build(n64_tree, n64_rows())
    cart, _program = report(n64_tree, n64)
    assert cart["code"]["matched"] == cart["code"]["total"] == 0x50 - 12
    assert cart["container"] == {
        "total": 0x1000 + 12,
        "image": 0x1000,
        "alignment": {"code": 12, "data": 0},
        "slack": {"code": 0, "data": 0},
    }
    assert whole(cart)
    assert _cart_problems(cart) == []
    broken = {**cart, "container": {**cart["container"], "image": 0}}
    assert _cart_problems(broken) == [f"container holds {0x1000 + 12} bytes but its parts take 12"]


@pytest.mark.parametrize(("name", "alignment"), [("gcc2_compiled.", 12), ("tableEnd", 8)])
def test_a_file_marker_claims_no_byte_and_any_other_label_does(n64_tree: Tree, name: str, alignment: int) -> None:
    assert run_n64(n64_tree, "dig") == 0
    seed_n64_map(n64_tree)
    seed_n64_build(n64_tree, n64_rows())
    folder = n64_tree.root / "versions" / "us"
    write_symbols(folder, [*read_symbols(folder), Symbol(name, 0x8000042C, 0, "label", "main.c")])
    cart, _program = report(n64_tree, n64)
    assert cart["container"]["alignment"] == {"code": alignment, "data": 0}


def test_an_n64_report_keeps_unproven_bytes_in_code(n64_tree: Tree) -> None:
    assert run_n64(n64_tree, "dig") == 0
    seed_n64_map(n64_tree)
    seed_n64_build(n64_tree, n64_rows("unmatched"))
    cart, _program = report(n64_tree, n64, {0x102C: b"\x00\x00\x00\x01"})
    assert cart["container"]["alignment"] == {"code": 0, "data": 0}
    assert cart["code"]["total"] == 0x50
    assert whole(cart)


@pytest.mark.parametrize(("label", "slack"), [("NoSize", 0), ("", 4)])
def test_a_linked_n64_report_counts_slack_between_objects(n64_tree: Tree, label: str, slack: int) -> None:
    code = bytearray(n64_code())
    code[0x2C:0x30] = RESIDUE
    rom = synth.n64_rom(bytes(code), n64_data(), entry=N64_CODE_BASE)
    n64_tree.dump.write_bytes(rom)
    config = n64_tree.root / "cakeunbake.toml"
    config.write_text(config.read_text().replace(n64_tree.digest, n64.digest(rom)))
    link(n64_tree, image=rom)
    folder = n64_tree.root / "build" / "us"
    placed = f" .text          0x{N64_CODE_BASE:016x}     0x"
    second = f" .text          0x{N64_CODE_BASE + 0x30:016x}     0x20 {GAME}"
    text = (folder / "game.map").read_text()
    (folder / "game.map").write_text(text.replace(f"{placed}50 {GAME}", f"{placed}2c {GAME}\n{second}"))
    behind = synth.Sym("EnemyThink", N64_CODE_BASE + 0x30, 0x20, 1, 2, ".text")
    (folder / "game.elf").write_bytes(elf([behind], skip="" if label else "NoSize"))
    assert go(n64_tree, "report") == 0
    cart = json.loads((n64_tree.root / "progress.json").read_text())["carts"][0]
    assert cart["container"]["slack"] == {"code": slack, "data": 0}
    assert cart["code"]["total"] == 0x50 - slack
    assert whole(cart)


@pytest.mark.parametrize(
    ("gap", "fill"),
    [
        (b"asset" + bytes(TAIL_RUN) + b"\xff" * 8, TAIL_RUN + 8),
        (b"asset" + b"\xff" * TAIL_RUN + bytes(TAIL_RUN) + b"\xff" * TAIL_RUN, 3 * TAIL_RUN),
        (b"asset" + bytes(TAIL_RUN - 1) + b"\xff" * 8, 8),
        (b"asset" + bytes(TAIL_RUN) + b"\x01" + b"\xff" * 8, 8),
        (b"asset" + bytes(TAIL_RUN) + b"\xff" * 8 + b"\x01", 0),
        (b"\x01" * TAIL_RUN * 2, 0),
        (b"asset" + bytes(3), 3),
        (b"", 0),
    ],
)
def test_only_long_uniform_runs_join_the_trailing_fill(gap: bytes, fill: int) -> None:
    assert len(gap) - tail_start(gap) == fill


def test_the_two_fill_runs_of_a_cartridge_tail_leave_the_blobs(n64_tree: Tree) -> None:
    assert run_n64(n64_tree, "dig") == 0
    seed_n64_map(n64_tree)
    seed_n64_build(n64_tree)
    project = load(n64_tree.root)
    program = load_program(n64, project.versions[0])
    tail = b"\x11" * 16 + bytes(TAIL_RUN) + b"\xff" * 32
    program = dataclasses.replace(program, data=program.data + tail)
    cart = measure(project, n64, project.versions[0], program).cart
    assert cart["container"]["image"] == 0x1000 + TAIL_RUN + 32
    assert cart["blobs"] == {"decoded": 0, "estimate": 0, "total": 16}
    assert whole(cart)


def test_a_ps2_report_splits_padding_from_the_elf_format(ps2_tree: Tree) -> None:
    assert run_n64(ps2_tree, "dig") == 0
    seed_ps2_map(ps2_tree)
    seed_ps2_build(ps2_tree)
    before, program = report(ps2_tree, ps2)
    assert before["container"]["alignment"] == {"code": 0, "data": 0}
    table = ps2_tree.root / "build" / "us" / "functions.tsv"
    table.write_text(table.read_text().replace("unmatched", "exact"))
    after, _program = report(ps2_tree, ps2)
    assert after["container"]["alignment"] == {"code": 4, "data": 0}
    assert after["container"]["image"] == before["container"]["total"]
    assert after["code"]["exact"] == after["code"]["total"] == before["code"]["total"] - 4
    assert whole(after)
    text = next(r for r in program.regions if r.vaddr == PS2_TEXT)
    odd, _program = report(ps2_tree, ps2, {text.offset + 0x3C: synth.pack([1], little=True)})
    assert odd["container"]["alignment"] == {"code": 0, "data": 0}
    assert odd["code"]["total"] == before["code"]["total"]


def test_the_linking_row_is_the_share_of_the_image_and_weighs_nothing() -> None:
    cart = {"rom_size": 1000, "container": container_bucket(100, ImagePadding(Padding([(0, 40)], [(40, 60)])))}
    assert linking_row(cart) == "linking   [███░░░░░░░░░░░░░░░░░]  16.00%  160 of 1,000"
    empty = {"rom_size": 1000, "container": container_bucket(0, ImagePadding())}
    assert linking_row(empty) == "linking   [░░░░░░░░░░░░░░░░░░░░]   0.00%  0 of 1,000"
    part = {"exact": 1, "fuzzy": 0, "total": 2}
    blobs = {"decoded": 0, "estimate": 0, "total": 0}
    scores = [version_score({**c, "code": part, "data": part, "blobs": blobs}) for c in (cart, empty)]
    assert scores[0] == scores[1]
