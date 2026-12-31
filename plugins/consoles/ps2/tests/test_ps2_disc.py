"""The whole disc partition, `disc.tsv` and the disc cart, on raw discs built in memory."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import struct
from pathlib import Path
from typing import Any

import pytest
import synth
from conftest import Tree, ps2_elf, run, seed_ps2_build, seed_ps2_map
from test_ps2_programs import BOOT, build_image, build_irx

from cakeunbake import tsv
from cakeunbake.binary.iso9660 import Iso9660
from cakeunbake.binary.sector import write_image
from cakeunbake.guard import readme
from cakeunbake.phase1 import disc, disccart, discmodules, discpart
from cakeunbake.phase1.load import load_program
from cakeunbake.phase1.report import measure, write_reports
from cakeunbake.plugin import PluginError
from cakeunbake.project import DiscSpec, ProjectError, Version, load
from cakeunbake_ps2 import irx, loader
from cakeunbake_ps2 import plugin as ps2

SIZE = 2048
SPEC = DiscSpec(filler=("1.",), blob_kinds=("music",))
FILLER = b"\xaa" * 5000
PACK = b"P4CK" * 3 + bytes(range(100)) + b"D" * 60
SPLITS = {
    "MUSIC.PAK": [
        {"start": 0, "size": 12, "kind": "archive"},
        {"start": 12, "size": 100, "kind": "music"},
        {"start": 112, "size": 60, "kind": "archive"},
    ]
}
VERSION = Version("us", Path("x"))


def raw_disc(files: dict[str, bytes] | None = None, tail: bytes = bytes(2 * SIZE)) -> bytes:
    """A raw Mode 2 disc of the files, with path tables and a tail."""
    module = build_irx()
    made = {
        "SYSTEM.CNF": BOOT,
        "SLUS_000.01": ps2_elf(),
        "A.IRX": module,
        "IOP.IMG": build_image([("SIFCMD", module)]),
        "1.": FILLER,
        "MUSIC.PAK": PACK,
        "OTHER.BIN": b"unknown bytes",
        **(files or {}),
    }
    volume = bytearray(synth.iso(made))
    at = len(volume) // SIZE
    struct.pack_into("<I", volume, 16 * SIZE + 132, 10)
    struct.pack_into("<I", volume, 16 * SIZE + 140, at)
    struct.pack_into(">I", volume, 16 * SIZE + 148, at + 1)
    volume += bytes(2 * SIZE) + tail
    ends = Iso9660(bytes(volume)).end_sectors()
    return b"".join(write_image(bytes(volume), mode=2, ends=ends, tail=at + 2))


def inputs(raw: bytes, decoded: list[Any] | None = None, spec: DiscSpec = SPEC) -> discpart.Inputs:
    return discpart.Inputs(spec, loader.load(disc.volume_of(raw), VERSION), SPLITS, decoded or [])


def total(rows: list[disc.Row], bucket: str, kind: str = "") -> int:
    return sum(r.size for r in rows[disc.HEADER_ROWS :] if r.bucket == bucket and kind in ("", r.kind))


def check(rows: list[disc.Row], raw: bytes) -> None:
    disc.check(rows, hashlib.sha256(raw).hexdigest())


def test_a_full_disc_adds_up_to_its_raw_bytes(tmp_path: Path) -> None:
    raw = raw_disc()
    rows = discpart.partition(raw, inputs(raw))
    check(rows, raw)
    positioned = rows[disc.HEADER_ROWS :]
    assert rows[2].size + sum(r.size for r in positioned) == len(raw) == rows[0].size
    assert rows[2].size == len(raw) // 2352 * 304
    assert total(rows, "container", "filler") == len(FILLER)
    assert total(rows, "container", "archives") == 72
    assert total(rows, "blobs", "music") == 100
    assert total(rows, "blobs", "other") == len(b"unknown bytes")
    modules = [r for r in positioned if r.processor == "r3000" and r.bucket == "code"]
    assert [(r.program, r.size) for r in modules] == [("A.IRX", 32), ("IOP.IMG/SIFCMD", 32)]
    disc.write(tmp_path / "disc.tsv", rows)
    assert disc.read(tmp_path / "disc.tsv") == rows


def test_bytes_that_are_not_one_value_are_no_fill() -> None:
    raw = raw_disc(tail=b"left over" + bytes(SIZE - 9))
    rows = discpart.partition(raw, inputs(raw))
    check(rows, raw)
    assert total(rows, "blobs", "other") == len(b"unknown bytes") + SIZE


@pytest.mark.parametrize(("change", "reason"), [(-1, "missing"), (1, "overlap")])
def test_a_missing_or_doubled_byte_stops_the_run(change: int, reason: str) -> None:
    raw = raw_disc()
    rows = discpart.partition(raw, inputs(raw))
    at = next(i for i, r in enumerate(rows) if r.path == "MUSIC.PAK")
    rows[at] = dataclasses.replace(rows[at], size=rows[at].size + change)
    with pytest.raises(disc.DiscError, match=reason):
        check(rows, raw)


def test_a_lost_last_row_or_another_disc_stops_the_run() -> None:
    raw = raw_disc()
    rows = discpart.partition(raw, inputs(raw))
    last = max(rows[disc.HEADER_ROWS :], key=lambda r: r.start)
    with pytest.raises(disc.DiscError, match="missing"):
        check([r for r in rows if r != last], raw)
    with pytest.raises(disc.DiscError, match="disc_hash"):
        check(rows, raw + b"x")
    with pytest.raises(disc.DiscError, match="whole sectors"):
        disc.volume_of(raw[:-1])


def test_a_pack_with_a_hole_stops_the_run() -> None:
    raw = raw_disc()
    broken = dataclasses.replace(inputs(raw), splits={"MUSIC.PAK": SPLITS["MUSIC.PAK"][:2]})
    with pytest.raises(disc.DiscError, match="missing or overlap"):
        discpart.partition(raw, broken)


@pytest.mark.parametrize(
    ("files", "filler", "reason"),
    [
        ({"1.": b"not one repeated unit " * 3 + b"x"}, ("1.",), "does not repeat"),
        ({"SYSTEM.CNF": BOOT + b"LOAD = cdrom0:\\1.;1\0"}, ("1.",), None),
        ({}, ("1.", "2."), "no file for: 2."),
    ],
)
def test_a_false_filler_claim_stops_the_run(
    files: dict[str, bytes], filler: tuple[str, ...], reason: str | None
) -> None:
    raw = raw_disc(files)
    given = inputs(raw, spec=DiscSpec(filler=filler, blob_kinds=("music",)))
    if reason is None:
        named = dataclasses.replace(given.programs[0], data=given.programs[0].data + b"\0cdrom0:\\1.;1\0")
        given = dataclasses.replace(given, programs=[named, *given.programs[1:]])
        reason = "a program names it"
    with pytest.raises(disc.DiscError, match=reason):
        discpart.partition(raw, given)


def filler_with_program_bytes(name: str, tail: bytes) -> tuple[bytes, discpart.Inputs]:
    """A disc with one filler file, and a boot program whose last bytes are `tail`."""
    raw = raw_disc({name: b"SJE!" * 8})
    given = inputs(raw, spec=DiscSpec(filler=(name,), blob_kinds=("music",)))
    boot = dataclasses.replace(given.programs[0], data=given.programs[0].data[: -len(tail)] + tail)
    return raw, dataclasses.replace(given, programs=[boot, *given.programs[1:]])


@pytest.mark.parametrize(
    "tail",
    [
        b"\x14.\x00\x00\x04\x00\x00\x004.\x00\x00\x04\x00\x00\x00",  # a relocation table of an IOP module
        b"\x004.\x00\x00\x00\x00\x00\x003.\x00\x00",  # the rank labels of a menu
    ],
)
def test_bytes_that_only_read_as_a_dot_name_leave_the_filler_claim(tail: bytes) -> None:
    raw, given = filler_with_program_bytes("4.", tail)
    rows = discpart.partition(raw, given)
    assert next(row.kind for row in rows if row.path == "4.") == disc.FILLER


@pytest.mark.parametrize(
    ("name", "tail"),
    [("4.", b"\0cdrom0:\\4.\0"), ("4.", b"\0DATA/4.\0"), ("4.", b"\x004.;1\0"), ("MOVIE.PSS", b"\0MOVIE.PSS\0")],
)
def test_a_program_that_names_a_filler_file_stops_the_run(name: str, tail: bytes) -> None:
    raw, given = filler_with_program_bytes(name, tail)
    with pytest.raises(disc.DiscError, match="a program names it"):
        discpart.partition(raw, given)


def entry(exact: bool, **change: object) -> dict[str, Any]:
    made: dict[str, Any] = {
        "path": "MUSIC.PAK",
        "start": 12,
        "size": 100,
        "exact": exact,
        "fields": [{"name": "samples", "start": 12, "size": 90}, {"name": "rest", "start": 102, "size": 10}],
    }
    if exact:
        made["encoded_sha256"] = hashlib.sha256(PACK[12:112]).hexdigest()
    return {**made, **change}


@pytest.mark.parametrize(("exact", "credit"), [(True, (90, 0)), (False, (0, 90))])
def test_only_named_fields_earn_credit(exact: bool, credit: tuple[int, int]) -> None:
    raw = raw_disc()
    rows = discpart.partition(raw, inputs(raw, [entry(exact)]))
    check(rows, raw)
    assert (sum(r.decoded for r in rows), sum(r.estimate for r in rows)) == credit


@pytest.mark.parametrize(
    ("decoded", "reason"),
    [
        ([entry(True, encoded_sha256="0" * 64)], "does not write the bytes"),
        ([entry(False, fields=[{"name": "samples", "start": 12, "size": 99}])], "missing or overlap"),
        ([entry(False, fields=[{"name": "", "start": 12, "size": 100}])], "needs a name"),
        ([entry(False), entry(False)], "no blob of its own"),
        ([entry(False, start=0, size=12, fields=[{"name": "a", "start": 0, "size": 12}])], "no blob of its own"),
        ([{"path": "MUSIC.PAK"}], "takes exactly the keys"),
    ],
)
def test_a_false_blob_claim_stops_the_run(decoded: list[Any], reason: str) -> None:
    raw = raw_disc()
    with pytest.raises(disc.DiscError, match=reason):
        discpart.partition(raw, inputs(raw, decoded))


def disc_tree(tree: Tree) -> bytes:
    """The PS2 tree as a project that tracks its whole disc."""
    raw = raw_disc()
    tree.dump.write_bytes(disc.volume_of(raw))
    (tree.root / "roms" / "disc.bin").write_bytes(raw)
    lines = [
        'disc = "roms/disc.bin"',
        f'disc_hash = "{hashlib.sha256(raw).hexdigest()}"',
        "[disc]",
        'media = "cd"',
        'filler = ["1."]',
        'blob_kinds = ["music"]',
    ]
    with (tree.root / "cakeunbake.toml").open("a") as handle:
        handle.write("\n".join(["", *lines]) + "\n")
    assert run(tree, "dig") == 0
    seed_ps2_map(tree)
    seed_ps2_build(tree)
    (tree.root / "build" / "us" / "disc-splits.json").write_text(json.dumps(SPLITS))
    return raw


def test_the_report_counts_the_whole_disc_with_and_without_it(ps2_tree: Tree) -> None:
    raw = disc_tree(ps2_tree)
    project = load(ps2_tree.root)
    version = project.versions[0]
    program = load_program(ps2, version)
    alone = measure(project, ps2, version, program)
    tracked = disccart.track(project, ps2, version, program, alone)
    cart = tracked.cart
    assert cart["rom_size"] == len(raw)
    assert sum(cart[k]["total"] for k in ("code", "data", "blobs", "container")) == len(raw)
    assert cart["code"]["total"] == alone.cart["code"]["total"] + 64
    assert cart["code"]["exact"] == alone.cart["code"]["exact"]
    assert [p["path"] for p in cart["programs"]] == ["SLUS_000.01", "A.IRX", "IOP.IMG/SIFCMD"]
    assert disccart.problems(cart) == []
    write_reports(project, ps2, [tracked])
    assert [f for f in readme.check(ps2_tree.root) if f.rule == "readme.progress-sync"] == []
    (ps2_tree.root / "roms" / "disc.bin").unlink()
    assert disccart.track(project, ps2, version, program, alone).cart == cart
    wrong = {**cart, "container": {**cart["container"], "image": cart["container"]["image"] + 1}}
    assert disccart.problems(wrong) == ["container kinds do not add up to the container image"]


def test_a_disc_table_takes_every_key(ps2_tree: Tree) -> None:
    with (ps2_tree.root / "cakeunbake.toml").open("a") as handle:
        handle.write('\n[disc]\nmedia = "cd"\n')
    with pytest.raises(ProjectError, match="takes exactly"):
        load(ps2_tree.root)


def test_the_report_counts_the_functions_of_the_other_programs(ps2_tree: Tree) -> None:
    disc_tree(ps2_tree)
    project = load(ps2_tree.root)
    version = project.versions[0]
    program = load_program(ps2, version)
    alone = measure(project, ps2, version, program)
    disccart.track(project, ps2, version, program, alone)
    table = project.version_dir(version.name) / discmodules.TABLE
    rows = tsv.read(table)
    assert [row["path"] for row in rows] == ["A.IRX", "IOP.IMG/SIFCMD"]
    (ps2_tree.root / "roms" / "disc.bin").unlink()
    tsv.write(table, discmodules.COLUMNS, [{**row, "functions": "3"} for row in rows])
    cart = disccart.track(project, ps2, version, program, alone).cart
    assert cart["functions"]["total"] == alone.cart["functions"]["total"] + 6
    tsv.write(table, discmodules.COLUMNS, rows[:1])
    with pytest.raises(disc.DiscError, match="does not list the programs"):
        disccart.track(project, ps2, version, program, alone)
    table.unlink()
    with pytest.raises(disc.DiscError, match="is not a table of"):
        disccart.track(project, ps2, version, program, alone)


def test_a_module_counts_its_returns_but_not_its_import_stubs() -> None:
    stubs = [irx.JR_RA, 0x24000004, irx.JR_RA, 0x24000005, 0, 0]
    words = [irx.JR_RA, 0, irx.IMPORT_MAGIC, 0, 0x102, 0, 0, *stubs, irx.JR_RA, 0]
    assert irx.function_count("A.IRX", struct.pack(f"<{len(words)}I", *words)) == 2
    with pytest.raises(PluginError, match="not made of words"):
        irx.function_count("A.IRX", bytes(3))
    broken = [irx.IMPORT_MAGIC, 0, 0, 0, 0, irx.JR_RA, 0x24000004, 1, 1]
    with pytest.raises(PluginError, match="has no end"):
        irx.function_count("A.IRX", struct.pack(f"<{len(broken)}I", *broken))
