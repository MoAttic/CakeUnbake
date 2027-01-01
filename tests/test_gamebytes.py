"""The rules that refuse game bytes by the path and content of a tracked file, and the stubs of data only units."""

from __future__ import annotations

from pathlib import Path

import pytest

from cakeunbake.guard import gamebytes, hygiene, stubs
from cakeunbake.project import load

UNIT_HEAD = "path\tobject\tbinary_name\tregion\tstart\tend\tkind\n"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
WORDS = b"\t0x00000001, 0x00000002, 0x00000003, 0x00000004, 0x00000005, 0x00000006,\n"
ASM_WORDS = b'\t"\\t.word\\t0x3f800000, 0x00000000\\n"\n'


def c_table(words: list[bytes]) -> bytes:
    rows = (b", ".join(b"0x" + word for word in words[at : at + 8]) for at in range(0, len(words), 8))
    return b"".join(b"    " + row + b",\n" for row in rows)


ROUNDS = gamebytes.SHA256_ROUND_WORDS
SHA256_SOURCE = b"static const uint32_t K[64] = {\n" + c_table(ROUNDS) + b"};\n"


def rules(rel: str, data: bytes) -> list[str]:
    return [finding.rule for finding in gamebytes.content_findings(rel, data)]


@pytest.mark.parametrize(
    ("rel", "data", "rule"),
    [
        (".cakeunbake/dig/us/strings.tsv", b"address\ttext\n", "hygiene.generated-folder"),
        ("asm/fn/a.s", b"nop\n", "hygiene.generated-folder"),
        ("docs/big.svg", b"a" * (gamebytes.MAX_BYTES + 1), "hygiene.large-file"),
        ("src/banner.png", PNG, "hygiene.binary-content"),
        ("docs/fake.png", b"NOTAPNG\x00\x01", "hygiene.binary-content"),
        ("x.s", b"# " + gamebytes.MARKER + b" a tool\n", "hygiene.data-dump"),
        ("data.s", b".word 1\n" * 64, "hygiene.data-dump"),
        ("src/a.c", b"unsigned int t[24] = {\n" + WORDS * 4 + b"};\n", "hygiene.data-dump"),
        ("src/b.c", b"__asm__(\n" + ASM_WORDS * 16 + b");\n", "hygiene.data-dump"),
        (
            "src/c.c",
            b'int u[12] __attribute__((section(".data"))) = {' + b"0x14000000, " * 12 + b"};\n",
            "hygiene.data-dump",
        ),
        ("src/d.c", c_table([*ROUNDS[:-1], b"c67178f3"]), "hygiene.data-dump"),
        ("src/e.c", c_table(ROUNDS[:32]), "hygiene.data-dump"),
        ("src/f.c", WORDS * 2 + c_table(ROUNDS) + WORDS * 2, "hygiene.data-dump"),
    ],
)
def test_game_bytes_are_refused(rel: str, data: bytes, rule: str) -> None:
    assert rules(rel, data) == [rule]


@pytest.mark.parametrize(
    ("rel", "data"),
    [
        ("docs/banner.png", PNG),
        ("src/a.c", b'__asm__(".include \\"asm/fn/foo.s\\"");\nint f(int x) { return x + 1; }\n'),
        ("data.s", b".word 1\n" * 63),
        ("notes.md", WORDS * 8),
        ("tools/sha256.c", SHA256_SOURCE),
        ("src/crlf.c", SHA256_SOURCE.upper().replace(b"\n", b"\r\n")),
    ],
)
def test_source_and_docs_images_pass(rel: str, data: bytes) -> None:
    assert rules(rel, data) == []


@pytest.mark.parametrize(
    "name", ["SLUS_200.90", "SYSTEM.CNF", "IOP.IMG", "ZDATA1.", "a.irx", "movie.pss", "model.tm2", "level.dat"]
)
def test_a_disc_file_is_refused_by_name(tmp_path: Path, name: str) -> None:
    (tmp_path / name).write_text("text\n")
    assert [f.rule for f in hygiene.file_findings(tmp_path, [tmp_path / name])] == ["hygiene.rom"]


def test_a_raw_disc_sector_is_refused_whatever_its_name(tmp_path: Path) -> None:
    (tmp_path / "track").write_bytes(hygiene.SECTOR_SYNC + bytes(100))
    assert "hygiene.rom" in [f.rule for f in hygiene.file_findings(tmp_path, [tmp_path / "track"])]


def test_a_stub_of_a_unit_that_is_data_in_every_version_is_refused(tmp_path: Path) -> None:
    (tmp_path / "cakeunbake.toml").write_text(
        '[project]\nconsole = "ps2"\n[[version]]\nname = "a"\ndump = "d"\n[[version]]\nname = "b"\ndump = "d"\n'
    )
    rows = {
        "a": "d.c\t0\td.c\t.data\t0x1\t0x2\tdata\nm.c\t0\tm.c\t.data\t0x2\t0x3\tdata\n",
        "b": "d.c\t0\td.c\t.rodata\t0x1\t0x2\tdata\nm.c\t0\tm.c\t.text\t0x2\t0x3\tcode\n",
    }
    for version, text in rows.items():
        (tmp_path / "versions" / version).mkdir(parents=True)
        (tmp_path / "versions" / version / "units.tsv").write_text(UNIT_HEAD + text)
    (tmp_path / "src").mkdir()
    for unit in ("d.c", "m.c"):
        stub = f'/* a stub */\n#include "x.h"\n__asm__(".include \\"asm/{unit}.0.s\\"");\n'
        (tmp_path / "src" / unit).write_text(stub)
    project = load(tmp_path)
    assert [f.path for f in stubs.check(project)] == ["src/d.c"]
    (tmp_path / "src" / "d.c").write_text('__asm__(".include \\"asm/d.c.0.s\\"");\nint table[2] = {1, 2};\n')
    assert stubs.check(project) == []
