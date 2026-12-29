"""The N64 plugin on a synthetic cartridge: dig, proposal, verify, recipe, report, lint and phase."""

from __future__ import annotations

import json
from itertools import pairwise
from pathlib import Path

import pytest
import synth
from conftest import PLAYER_C, PLAYER_H, Row, Tree, n64_rom, run, seed_n64_build, seed_n64_map, seed_proof

from cakeunbake import tsv
from cakeunbake.phase1.model import Symbol, Unit, read_units, write_symbols, write_units
from cakeunbake.plugin import PluginError
from cakeunbake.project import Segment, Version, load
from cakeunbake.recipe.run import apply_all
from cakeunbake_n64 import plugin as n64
from cakeunbake_n64.rom import to_z64

NAMED_ROWS: list[Row] = [
    ("PlayerUpdate", 0x80000400, 32, "game/player.c", "exact", 1.0, "src/game/player.c"),
    ("PlayerHelper", 0x80000420, 12, "game/player.c", "fuzzy", 0.9, "src/game/player.c"),
    ("EnemyThink", 0x80000430, 12, "game/enemy.c", "unmatched", 0.0, ""),
    ("osInitialize", 0x80000440, 12, "lib/ultra/os/initialize.c", "unmatched", 0.0, ""),
]


def test_rom_orders_turn_into_z64() -> None:
    rom = n64_rom()
    assert to_z64(rom) == (rom, "z64")
    assert to_z64(synth.swap_v64(rom)) == (rom, "v64")
    assert to_z64(synth.swap_n64(rom)) == (rom, "n64")
    with pytest.raises(PluginError):
        to_z64(bytes(0x2000))
    with pytest.raises(PluginError):
        to_z64(b"short")


def test_unpack_reads_the_header_and_segments() -> None:
    rom = n64_rom()
    program = n64.unpack(rom, Version("us", Path("x"), segments=(Segment("main", 0x1000, 0x1050, 0x80000400),)))
    facts = dict(program.facts)
    assert facts["title"] == "SYNTHETIC TEST"
    assert facts["game code"] == "NSYE"
    assert facts["order"] == "z64"
    assert [r.name for r in program.regions] == ["header", "boot", "main"]
    assert program.read(0x80000400, 4) == bytes.fromhex("27BDFFE8")
    default = n64.unpack(rom, Version("us", Path("x")))
    assert default.regions[-1].name == "main"
    assert default.regions[-1].vaddr == 0x80000400
    with pytest.raises(PluginError):
        n64.unpack(rom, Version("us", Path("x"), segments=(Segment("bad", 0x1000, 0x900000, 0),)))


def test_sdk_names_and_paths() -> None:
    assert n64.library_of_name("osInitialize") == "lib/ultra"
    assert n64.library_of_name("alSynNew") == "lib/ultra"
    assert n64.library_of_name("allocPlayer") is None
    assert n64.library_of_path("libultra/io/pimgr.c") == "lib/ultra/io/pimgr.c"
    assert n64.hash_algorithm == "sha1"
    assert not n64.abi.little


RECIPE = (
    ("name", "func_80000400", "PlayerUpdate"),
    ("name", "func_80000420", "PlayerHelper"),
    ("name", "func_80000440", "osInitialize"),
    ("move", "unmapped/main_80000400.s", "game/player.c"),
    ("split", "game/player.c", "0x80000430", "game/enemy.c"),
    ("split", "game/enemy.c", "0x80000440", "lib/ultra/os/initialize.c"),
)
NAMED_UNITS = ["game/player.c", "game/enemy.c", "lib/ultra/os/initialize.c"]


def named_tree(tree: Tree) -> None:
    """The map of the tree once the steps of `RECIPE` named and split it."""
    seed_n64_map(tree)
    folder = tree.root / "versions" / "us"
    kept = [unit for unit in read_units(folder) if unit.kind != "code"]
    bounds = pairwise((0x80000400, 0x80000430, 0x80000440, 0x80000450))
    code = [Unit(path, "main", start, end, "code") for path, (start, end) in zip(NAMED_UNITS, bounds, strict=True)]
    write_units(folder, [*code, *kept])
    write_symbols(folder, [Symbol(name, at, size, "func", unit) for name, at, size, unit, *_ in NAMED_ROWS])


def test_n64_dig_and_proposal(n64_tree: Tree) -> None:
    root = n64_tree.root
    assert run(n64_tree, "dig") == 0
    dig_dir = root / ".cakeunbake" / "dig" / "us"
    finds = tsv.read(dig_dir / "table1-finds.tsv")
    kinds = {(f["kind"], f["name"]) for f in finds}
    assert ("assert path", "src/game/enemy.c") in kinds
    assert ("printf label", "PlayerUpdate") in kinds
    assert ("header", "SYNTHETIC TEST") in kinds
    files = {f["path"]: f for f in tsv.read(dig_dir / "table2-files.tsv")}
    assert files["src/game/player.c"]["state"] == "open"

    assert run(n64_tree, "proposal") == 0
    assert 'functions = "PascalCase"' in (dig_dir / "scheme.toml").read_text()


def test_n64_recipe_names_and_splits_the_map(n64_tree: Tree) -> None:
    root = n64_tree.root
    seed_n64_map(n64_tree)
    for argv in RECIPE:
        assert run(n64_tree, "recipe", *argv) == 0
    apply_all(load(root), root / "recipes" / "main.toml")
    units = tsv.read(root / "versions" / "us" / "units.tsv")
    assert [u["path"] for u in units if u["kind"] == "code"] == NAMED_UNITS


def test_n64_renameproof_builds_the_same_image(n64_tree: Tree) -> None:
    root = n64_tree.root
    seed_n64_map(n64_tree)
    seed_n64_build(n64_tree)
    seed_proof(n64_tree)
    assert run(n64_tree, "verify") == 0
    assert (root / "build" / "us" / "us.z64").read_bytes() == n64_tree.dump.read_bytes()
    assert run(n64_tree, "recipe", *RECIPE[0]) == 0
    assert run(n64_tree, "recipe", "renameproof") == 0


def written_tree(tree: Tree) -> None:
    """The named tree with the sources of one unit and its build."""
    root = tree.root
    named_tree(tree)
    (root / "src" / "game").mkdir(parents=True)
    (root / "include" / "game").mkdir(parents=True)
    (root / "src" / "game" / "player.c").write_text(PLAYER_C)
    (root / "include" / "game" / "player.h").write_text(PLAYER_H)
    seed_n64_build(tree, NAMED_ROWS)


def test_n64_report(n64_tree: Tree) -> None:
    root = n64_tree.root
    written_tree(n64_tree)
    assert run(n64_tree, "verify") == 0

    assert run(n64_tree, "report") == 0
    progress = json.loads((root / "progress.json").read_text())
    assert progress["schema"] == 2
    entry = progress["carts"][0]
    assert entry["functions"] == {"matched": 2, "exact": 1, "fuzzy": 1, "total": 4}
    assert entry["code"]["exact"] == 32
    assert entry["hash"]["match"] is True
    assert entry["hash"]["algorithm"] == "sha1"
    assert entry["hash"]["expected"] == n64_tree.digest
    readme = (root / "README.md").read_text()
    assert "<!-- progress -->" in readme
    assert "functions [█████▒▒▒▒▒░░░░░░░░░░]  25.00% (~50.00%)  1 of 4" in readme
    assert f"us (NSYE, North America). SHA256 `{entry['sha256']}`" in readme
    assert "<img " not in readme
    assert "|---|" in readme.splitlines()
    assert (root / "docs" / "Artifacts" / "overview-us.svg").read_text().startswith("<svg")
    doc = json.loads((root / "docs" / "Artifacts" / "map-us.json").read_text())
    assert [f[0] for f in doc["fns"]] == ["PlayerUpdate", "PlayerHelper", "EnemyThink", "osInitialize"]
    assert doc["fns"][0][3:] == [100.0, "src/game/player.c", 8]


def test_n64_proposal_and_lint(n64_tree: Tree) -> None:
    assert run(n64_tree, "dig") == 0
    assert run(n64_tree, "proposal") == 0
    written_tree(n64_tree)
    assert run(n64_tree, "lint") == 0


def test_n64_phase(n64_tree: Tree) -> None:
    assert run(n64_tree, "dig") == 0
    written_tree(n64_tree)
    assert run(n64_tree, "verify") == 0
    assert run(n64_tree, "phase") == 0
    assert run(n64_tree, "phase", "--require", "0") == 0
    assert run(n64_tree, "phase", "--require", "1") == 1


def test_a_v64_dump_verifies_against_the_z64_hash(n64_tree: Tree) -> None:
    n64_tree.dump.write_bytes(synth.swap_v64(n64_rom()))
    seed_n64_map(n64_tree)
    seed_n64_build(n64_tree)
    assert run(n64_tree, "verify") == 0
