"""Tests for canonical zero-pipe-table README reports and [report] project fields."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from fractions import Fraction
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from conftest import PLAYER_C, PLAYER_H, Tree, seed_n64_build, seed_n64_map, seed_ps2_build, seed_ps2_map
from conftest import run as run_n64

from cakeunbake.guard.cheats import TaintCache
from cakeunbake.phase1.bars import bar, row
from cakeunbake.phase1.load import load_program
from cakeunbake.phase1.report import END, START, MeasureCache, art_dir, measure, readme_block
from cakeunbake.phase1.weighted import floor_percent, overall, version_score
from cakeunbake.project import Project, Version, load
from cakeunbake_n64 import plugin as n64
from cakeunbake_ps2 import plugin as ps2


def _project(
    tmp_path: Path, versions: list[str], *, map_version: str = "", map_link: str = "", map_repo: str = ""
) -> Project:
    return Project(
        root=tmp_path,
        name="Example",
        console="n64",
        versions=[Version(v, tmp_path / f"{v}.z64", image=f"{v}.z64") for v in versions],
        src=tmp_path / "src",
        include=[tmp_path / "include"],
        asm=tmp_path / "asm",
        build=tmp_path / "build",
        map_version=map_version or versions[0],
        map_link=map_link,
        map_repo=map_repo,
    )


def _cart(
    version: str,
    *,
    rom_size: int,
    code: tuple[int, int, int],
    data: tuple[int, int, int],
    functions: tuple[int, int, int],
    blobs: tuple[int, int],
    sha256: str,
    container: int = 0,
    cartridge_id: str = "",
    region: str = "",
    description: str = "",
    game_id: str = "GAME",
    country: str = "North America",
) -> dict[str, Any]:
    return {
        "id": game_id,
        "version": version,
        "rom_size": rom_size,
        "code": {
            "matched": code[0] + code[1],
            "exact": code[0],
            "fuzzy": code[1],
            "total": code[2],
            "packed": {"exact": 0, "fuzzy": 0, "total": 0},
        },
        "packed_rom": {"exact": 0, "fuzzy": 0, "total": 0},
        "data": {
            "matched": data[0] + data[1],
            "exact": data[0],
            "fuzzy": data[1],
            "total": data[2],
            "packed": {"exact": 0, "total": 0},
        },
        "functions": {
            "matched": functions[0] + functions[1],
            "exact": functions[0],
            "fuzzy": functions[1],
            "total": functions[2],
        },
        "blobs": {"decoded": blobs[0], "estimate": 0, "total": blobs[1]},
        "container": {
            "total": container,
            "image": container,
            "alignment": {"code": 0, "data": 0},
            "slack": {"code": 0, "data": 0},
        },
        "header": {"game_id": game_id, "country": country, "bytes": 0},
        "sha256": sha256,
        "cartridge_id": cartridge_id,
        "region": region,
        "description": description,
        "hash": {"algorithm": "sha1", "expected": "0" * 40, "built": "0" * 40, "match": True},
    }


def test_bar_and_row_flooring_and_fuzzy_reach() -> None:
    assert bar(1653898, 2766611, 7859454) == "████▒▒▒░░░░░░░░░░░░░"
    assert bar(0, 0, 100) == "░" * 20
    assert bar(100, 100, 100) == "█" * 20
    assert bar(0, 0, 0) == "░" * 20

    exact_only = row("data", 9, 27104, 27104, 789700)
    assert exact_only == "data      [░░░░░░░░░░░░░░░░░░░░]   3.43%  27,104 of 789,700"
    assert "(~" not in exact_only

    with_fuzzy = row("code", 9, 529012, 901500, 978924)
    assert with_fuzzy == "code      [██████████▒▒▒▒▒▒▒▒░░]  54.04% (~92.09%)  529,012 of 978,924"

    full = row("all", 8, 41938786, 41938786, 41938786)
    assert full == "all      [████████████████████]  100.00%  41,938,786 of 41,938,786"


def test_readme_block_canonical_zero_pipe_table_layout(tmp_path: Path) -> None:
    carts = [
        _cart(
            "us-2.0",
            rom_size=2606981,
            code=(529012, 372488, 978924),
            data=(27104, 0, 789700),
            functions=(2172, 486, 2669),
            blobs=(0, 838273),
            sha256="1" * 64,
            cartridge_id="SLUS-20090",
            region="North America",
            description="NTSC release, v2.00.",
        ),
        _cart(
            "eu",
            rom_size=2714195,
            code=(529852, 372600, 979820),
            data=(27024, 0, 895924),
            functions=(2172, 486, 2669),
            blobs=(0, 838367),
            sha256="2" * 64,
            cartridge_id="SLES-50078",
            region="Europe",
            description="PAL release, v1.00",
        ),
    ]
    proj = _project(
        tmp_path, ["us-2.0", "eu"], map_version="us-2.0", map_link="https://example.org/map/", map_repo="demo"
    )
    text = readme_block(proj, n64, carts)
    lines = text.splitlines()

    assert lines[0] == START
    assert lines[-1] == END
    assert "bytes" not in text
    assert ".." not in text

    # Top <pre> block has all + each version padded to max_len + 1 (7) + space before [
    assert lines[1].startswith("<pre><code>all     [")
    assert "%)</code><br><code>us-2.0  [" in lines[1]
    assert "%)</code><br><code>eu      [" in lines[1]

    # Overview SVG immediately after top <pre>, separated by one blank line, linked with anchor
    assert lines[2] == ""
    image = '<img src="docs/Artifacts/overview-us-2.0.svg" width="720">'
    assert lines[3] == f'<a href="https://example.org/map/#demo-us-2.0">{image}</a>'

    # Per-version single column table: header row, separator row, then the <pre> row
    assert lines[4] == ""
    assert lines[5] == f"| us-2.0 (SLUS-20090, North America). NTSC release, v2.00. SHA256 `{'1' * 64}` |"
    assert lines[6] == "|---|"
    assert lines[7].startswith("| <pre><code>code      [")
    assert "</code><br><code>data      [" in lines[7]
    assert "</code><br><code>functions [" in lines[7]
    assert "</code><br><code>blobs     [" in lines[7]
    assert "</code><br><code>linking   [" in lines[7]
    assert lines[7].endswith("  100.00%  0 of 0</code></pre> |")

    assert lines[8] == ""
    assert lines[9] == f"| eu (SLES-50078, Europe). PAL release, v1.00. SHA256 `{'2' * 64}` |"


def test_readme_block_map_link_variants(tmp_path: Path) -> None:
    cart = _cart(
        "us", rom_size=1000, code=(500, 0, 500), data=(0, 0, 500), functions=(1, 0, 1), blobs=(0, 0), sha256="a" * 64
    )
    plain = readme_block(_project(tmp_path, ["us"]), n64, [cart])
    assert "<img " not in plain

    with_link_only = readme_block(_project(tmp_path, ["us"], map_link="https://example.org/nrw/"), n64, [cart])
    assert (
        '<a href="https://example.org/nrw/"><img src="docs/Artifacts/overview-us.svg" width="720"></a>'
        in with_link_only
    )

    with_hash_already = readme_block(
        _project(tmp_path, ["us"], map_link="https://example.org/map/#custom", map_repo="nrw"), n64, [cart]
    )
    assert (
        '<a href="https://example.org/map/#custom"><img src="docs/Artifacts/overview-us.svg" width="720"></a>'
        in with_hash_already
    )


def test_project_report_fields_and_measure_facts(n64_tree: Tree) -> None:
    root = n64_tree.root
    toml = root / "cakeunbake.toml"
    toml.write_text(
        toml.read_text() + '\n[report]\nmap_version = "us"\nmap_link = "https://example.org/map/"\nmap_repo = "synth"\n'
    )
    # Add version facts to [[version]]
    text = toml.read_text().replace(
        'name = "us"\n',
        'name = "us"\ncartridge_id = "NUS-NSYE-0"\nregion = "USA"\ndescription = "Synthetic NTSC cart."\n',
        1,
    )
    toml.write_text(text)

    project = load(root)
    assert project.map_version == "us"
    assert project.map_link == "https://example.org/map/"
    assert project.map_repo == "synth"

    assert run_n64(n64_tree, "dig") == 0
    seed_n64_map(n64_tree)
    seed_n64_build(n64_tree)
    (root / "src" / "game").mkdir(parents=True)
    (root / "include" / "game").mkdir(parents=True)
    (root / "src" / "game" / "player.c").write_text(PLAYER_C)
    (root / "include" / "game" / "player.h").write_text(PLAYER_H)
    for step in ("verify", "report"):
        assert run_n64(n64_tree, step) == 0

    expected_sha256 = hashlib.sha256(n64_tree.dump.read_bytes()).hexdigest()
    cart = json.loads((root / "progress.json").read_text())["carts"][0]
    assert cart["sha256"] == expected_sha256
    assert cart["hash"]["algorithm"] == "sha1"
    assert cart["hash"]["expected"] == n64_tree.digest
    assert cart["cartridge_id"] == "NUS-NSYE-0"
    assert cart["region"] == "USA"
    assert cart["description"] == "Synthetic NTSC cart."

    readme = (root / "README.md").read_text()
    assert (
        '<a href="https://example.org/map/#synth-us"><img src="docs/Artifacts/overview-us.svg" width="720"></a>'
        in readme
    )
    assert f"us (NUS-NSYE-0, USA). Synthetic NTSC cart. SHA256 `{expected_sha256}`" in readme
    assert "|---|" in readme.splitlines()


def test_bar_uses_whole_numbers_only() -> None:
    total = 10**18
    assert bar(total - 1, total - 1, total) == "█" * 19 + "░"
    assert bar(29, 29, 100, width=100).count("█") == 29
    assert bar(50, 10, 100) == "█" * 10 + "░" * 10
    assert bar(5, 9, 0) == "░" * 20
    assert bar(200, 300, 100) == "█" * 20


def test_the_weights_of_a_binary_with_blobs_and_without() -> None:
    half = partial(_cart, rom_size=1000, functions=(1, 0, 2), sha256="a" * 64)
    assets = half("n64", code=(50, 25, 100), data=(100, 0, 100), blobs=(0, 100))
    score = version_score(assets)
    assert (score.exact, score.reach) == (Fraction(52, 100), Fraction(72, 100))
    pure = half("ps2", code=(50, 25, 100), data=(100, 0, 100), blobs=(0, 0))
    score = version_score(pure)
    assert (score.exact, score.reach) == (Fraction(52, 92), Fraction(72, 92))
    both = overall([assets, pure])
    assert both.exact == (Fraction(52, 100) + Fraction(52, 92)) / 2
    assert floor_percent(Fraction(80, 92)) == 86.95
    assert floor_percent(Fraction(12, 92)) == 13.04


@pytest.mark.parametrize(
    ("code", "data", "blobs", "exact"),
    [
        ((0, 0, 100), (0, 0, 0), (0, 0), Fraction(0)),
        ((50, 0, 100), (0, 0, 0), (0, 0), Fraction(1, 2)),
        ((100, 0, 100), (0, 0, 0), (0, 0), Fraction(1)),
        ((50, 0, 100), (0, 0, 0), (100, 100), Fraction(48, 88)),
        ((0, 0, 0), (5, 0, 10), (0, 0), Fraction(1, 2)),
        ((0, 0, 0), (0, 0, 0), (0, 0), Fraction(0)),
    ],
)
def test_an_empty_bucket_is_no_progress_and_weighs_nothing(
    code: tuple[int, int, int], data: tuple[int, int, int], blobs: tuple[int, int], exact: Fraction
) -> None:
    cart = _cart("us", rom_size=1000, code=code, data=data, functions=(0, 0, 0), blobs=blobs, sha256="a" * 64)
    score = version_score(cart)
    assert (score.exact, score.reach) == (exact, exact)


def test_the_container_weighs_nothing(tmp_path: Path) -> None:
    cart = _cart("us", rom_size=10, code=(1, 0, 2), data=(1, 0, 1), functions=(1, 0, 2), blobs=(0, 0), sha256="a" * 64)
    heavy = {**cart, "rom_size": 10**9, "container": {"total": 10**9}}
    assert version_score(heavy) == version_score(cart)
    text = readme_block(_project(tmp_path, ["us"]), n64, [heavy])
    assert "56.52%</code><br>" in text
    assert "<code>blobs " not in text


def test_a_cart_without_blobs_has_no_blobs_row_and_no_bar_reads_na(tmp_path: Path) -> None:
    empty = partial(_cart, rom_size=10, code=(0, 0, 0), data=(0, 0, 0), functions=(0, 0, 0), blobs=(0, 0))
    carts = [empty("us", sha256="a" * 64), empty("eu", sha256="b" * 64)]
    text = readme_block(_project(tmp_path, ["us", "eu"]), n64, carts)
    tables = [line for line in text.splitlines() if line.startswith("| <pre>")]
    assert len(tables) == len(carts)
    for table in tables:
        labels = [cell.split()[0] for cell in table.removeprefix("| <pre>").split("<code>")[1:]]
        assert labels == ["code", "data", "functions", "linking"]
    assert "n/a" not in text.lower()


def test_the_n64_report_keeps_dead_code_in_code_and_fill_in_the_container(n64_tree: Tree) -> None:
    assert run_n64(n64_tree, "dig") == 0
    seed_n64_map(n64_tree)
    seed_n64_build(n64_tree)
    project = load(n64_tree.root)
    version = project.versions[0]
    program = load_program(n64, version)
    end = len(program.data)
    # Past the segments: fill up to a decoded asset, unclaimed asset bytes, then the trailing fill.
    tail = b"\xff" * 16 + b"\x11" * 16 + b"\x22" * 8 + b"\x00" * 24
    program = dataclasses.replace(program, data=program.data + tail)
    asset = {"start": end + 16, "end": end + 32, "name": "a", "kind": "asset", "exact": True}
    (project.build / "us" / "blobs-decoded.json").write_text(json.dumps([asset]))
    cart = measure(project, n64, version, program).cart
    assert cart["container"]["total"] == cart["container"]["image"] == 0x1000 + 16 + 24
    assert cart["blobs"] == {"decoded": 16, "estimate": 0, "total": 24}
    # Functions nothing calls stay in the code total, matched or not.
    assert cart["code"]["total"] == 0x50
    assert cart["code"]["exact"] + cart["code"]["fuzzy"] < cart["code"]["total"]
    assert sum(cart[k]["total"] for k in ("code", "data", "blobs", "container")) == cart["rom_size"]


def test_a_decoded_fill_run_counts_as_container_not_as_blobs(n64_tree: Tree) -> None:
    assert run_n64(n64_tree, "dig") == 0
    seed_n64_map(n64_tree)
    seed_n64_build(n64_tree)
    project = load(n64_tree.root)
    version = project.versions[0]
    program = load_program(n64, version)
    end = len(program.data)
    program = dataclasses.replace(program, data=program.data + b"\xff" * 16 + b"\x22" * 8 + b"\x00" * 24)
    spans = [
        {"start": end, "end": end + 16, "name": "f", "kind": "padding", "exact": True},
        {"start": end + 16, "end": end + 24, "name": "v", "kind": "padding", "exact": True},
        {"start": end + 24, "end": end + 48, "name": "z", "kind": "fill", "exact": True},
    ]
    (project.build / "us" / "blobs-decoded.json").write_text(json.dumps(spans))
    cart = measure(project, n64, version, program).cart
    assert cart["container"]["total"] == cart["container"]["image"] == 0x1000 + 16 + 24
    assert cart["blobs"] == {"decoded": 8, "estimate": 0, "total": 8}
    assert sum(cart[k]["total"] for k in ("code", "data", "blobs", "container")) == cart["rom_size"]


def test_the_ps2_report_counts_the_elf_format_as_container(ps2_tree: Tree) -> None:
    assert run_n64(ps2_tree, "dig") == 0
    seed_ps2_map(ps2_tree)
    seed_ps2_build(ps2_tree)
    project = load(ps2_tree.root)
    version = project.versions[0]
    program = load_program(ps2, version)
    cart = measure(project, ps2, version, program).cart
    assert cart["blobs"] == {"decoded": 0, "estimate": 0, "total": 0}
    assert cart["code"]["total"] == sum(r.size for r in program.code_regions())
    assert cart["container"]["total"] == cart["rom_size"] - cart["code"]["total"] - cart["data"]["total"]


def test_a_signature_closed_by_a_conditional_has_a_line(tmp_path: Path) -> None:
    text = "#if A\nint first(int a,\n          int b)\n#else\nint *second(int a)\n#endif\n{\n    return 0;\n}\n"
    (tmp_path / "a.c").write_text(text, encoding="utf-8")
    lines = MeasureCache(tmp_path, TaintCache()).lines
    assert [lines.of("a.c", name) for name in ("first", "second", "third")] == [2, 5, 0]


def test_the_docs_folder_is_the_project_setting(tmp_path: Path, n64_tree: Tree) -> None:
    assert art_dir(_project(tmp_path, ["us"])) == "docs/Artifacts"
    assert load(n64_tree.root).docs_dir == "docs/Artifacts"
    with (n64_tree.root / "cakeunbake.toml").open("a") as handle:
        handle.write('\n[report]\ndocs_dir = "pages"\n')
    (n64_tree.root / "pages" / "Artifacts").mkdir(parents=True)
    assert art_dir(load(n64_tree.root)) == "pages"
