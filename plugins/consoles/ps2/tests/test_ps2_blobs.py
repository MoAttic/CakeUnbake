"""The PS2 blob decoders, on an ELF built in memory with every kind of blob."""

from __future__ import annotations

import json
import struct
from itertools import pairwise
from pathlib import Path

import pytest

from cakeunbake.cli import main
from cakeunbake_ps2 import blobs, mdebug, tables

SECTION_NAMES = [".text", ".reginfo", ".mdebug", ".strtab", ".symtab", ".stab", ".stabstr", ".shstrtab"]
TEXT = struct.pack("<4I", 1, 2, 3, 4)
TEXT_AT = 0x100


def _strtab(names: list[str]) -> tuple[bytes, dict[str, int]]:
    out, offsets = b"\0", {}
    for name in names:
        offsets[name] = len(out)
        out += name.encode() + b"\0"
    return out, offsets


def _mdebug(base: int) -> bytes:
    """A symbolic section with one file of one procedure, its tables right after the header."""
    strings = _strtab(["file.c", "fn"])[0][1:]  # the local strings of a file start with its first one
    lines = bytes([0x01, 0x11, 0x80, 0xFF, 0xFE])
    parts = [
        lines,
        mdebug.PDR.pack(0x100, 1, 0, 0, 0, 0xFFFFFFFF, 0, 0, 0, 29, 31, 1, 2, 0),
        mdebug.LOCAL_SYMBOL.pack(0, 0x100, 0x11) + mdebug.LOCAL_SYMBOL.pack(7, 0x100, 0x21),
        strings,
        b"ext\0",
        mdebug.FILE_DESCRIPTOR.pack(0x100, 0, 0, len(strings), 0, 2, 0, 3, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(lines)),
        mdebug.EXTERNAL_SYMBOL.pack(0, 0, 0, 0x100, 0x21),
    ]
    at = [base + mdebug.HDRR.size]
    for part in parts:
        at.append(at[-1] + len(part))
    lines_at, procedures_at, symbols_at, strings_at, external_strings_at, files_at, externals_at, _ = at
    header = mdebug.Header(
        mdebug.HDRR_MAGIC, 0, 3, len(lines), lines_at, 0, 0, 1, procedures_at, 2, symbols_at, 0, 0, 0, 0,
        len(strings), strings_at, len(parts[4]), external_strings_at, 1, files_at, 0, 0, 1, externals_at,
    )  # fmt: skip
    return mdebug.HDRR.pack(*header) + b"".join(parts)


def build_image() -> bytes:
    """A small ELF whose sections cover every kind of blob."""
    names, name_at = _strtab(SECTION_NAMES)
    strings, string_at = _strtab(["alpha", "beta"])
    symbols = blobs.SYMBOL.pack(0, 0, 0, 0, 0, 0) + blobs.SYMBOL.pack(string_at["alpha"], 0x100, 8, 0x12, 0, 1)
    symbols += blobs.SYMBOL.pack(string_at["beta"] + 1, 0x108, 4, 0x11, 0, 1)
    stab_strings, stab_at = _strtab(["main.c"])
    stab = blobs.STAB.pack(stab_at["main.c"], 0x64, 0, 0, 0x100) + blobs.STAB.pack(0, 0x80, 0, 3, 0)
    image = bytearray(TEXT_AT) + TEXT
    text = (name_at[".text"], blobs.SHT_PROGBITS, 6, 0x200000, TEXT_AT, len(TEXT), 0, 0, 16, 0)
    sections = [(0,) * 10, text]
    reginfo = blobs.REGINFO.pack(1, 0, 0, 0, 0, 0x2000)
    reginfo_at = len(image)
    contents = [
        (".reginfo", blobs.SHT_MIPS_REGINFO, reginfo, 0),
        (".mdebug", blobs.SHT_MIPS_DEBUG, _mdebug(reginfo_at + len(reginfo)), 0),
        (".strtab", blobs.SHT_STRTAB, strings, 0),
        (".symtab", blobs.SHT_SYMTAB, symbols, 4),
        (".stab", blobs.SHT_PROGBITS, stab, 7),
        (".stabstr", blobs.SHT_STRTAB, stab_strings, 0),
        (".shstrtab", blobs.SHT_STRTAB, names, 0),
    ]
    for label, kind, data, link in contents:
        sections.append((name_at[label], kind, 0, 0, len(image), len(data), link, 0, 4, 0))
        image += data
        image += b"\0" * (-len(image) % 4)
    table_at = len(image)
    for section in sections:
        image += blobs.SECTION_HEADER.pack(*section)
    ident = b"\x7fELF\x01\x01\x01" + b"\0" * 9
    image[: blobs.ELF_HEADER.size] = blobs.ELF_HEADER.pack(
        ident, 2, 8, 1, 0x200000, 52, table_at, 0, 52, 32, 1, 40, len(sections), len(sections) - 1
    )
    program = (1, TEXT_AT, 0x200000, 0x200000, len(TEXT), len(TEXT), 5, 0x1000)
    image[52:84] = blobs.PROGRAM_HEADER.pack(*program)
    return bytes(image)


def test_every_blob_byte_is_decoded_into_sorted_disjoint_spans() -> None:
    raw = build_image()
    spans = blobs.decode(raw)
    assert sum(s.end - s.start for s in spans) == len(raw) - blobs.HEADER_SIZE - len(TEXT)
    assert all(a.end <= b.start for a, b in pairwise(spans))
    assert {"mips-reginfo", "elf-section-table", "elf-symbols", "stab", "ecoff-lines"} <= {s.kind for s in spans}


def test_a_stray_padding_byte_is_refused() -> None:
    raw = bytearray(build_image())
    raw[blobs.HEADER_SIZE + 3] = 7
    with pytest.raises(tables.BlobError, match="neither decoded nor zero padding"):
        blobs.decode(bytes(raw))


def test_tables_refuse_bad_names_missing_terminators_and_part_records() -> None:
    with pytest.raises(tables.BlobError):
        blobs.decode_symtab(".symtab", blobs.SYMBOL.pack(99, 0, 0, 0, 0, 0), b"\0abc\0")
    with pytest.raises(tables.BlobError):
        tables.strings("t", b"\0abc")
    with pytest.raises(tables.BlobError):
        tables.records("t", b"\0" * 13, blobs.SYMBOL)


def test_the_line_stream_reads_an_escaped_delta_and_refuses_a_cut_one() -> None:
    tokens = mdebug.decode_lines("l", bytes([0x02, 0x83, 0x01, 0x02, 0xF0]))
    assert tokens[1:] == [(4, 0x0102, True), (1, -1, False)]
    with pytest.raises(tables.BlobError):
        mdebug.decode_lines("l", bytes([0x80, 0x01]))


def test_vu_bytes_are_whole_instruction_words() -> None:
    assert blobs.decode_vu("o", struct.pack("<4I", 1, 2, 3, 4)) == [(1, 2), (3, 4)]
    with pytest.raises(tables.BlobError):
        blobs.decode_vu("o", b"\0" * 12)


def test_overlay_names_must_point_into_the_overlay_strings() -> None:
    names = b"\0.one\0"
    sections = [
        blobs.Section(*(0,) * 10),
        blobs.Section(0, blobs.SHT_OVERLAY_TABLE, 1, 0x500, 0, 12, 0, 0, 0, 0),
        blobs.Section(0, blobs.SHT_STRTAB, 1, 0x500, 0, len(names), 0, 0, 0, 0),
    ]
    blobs.decode_overlay_table(blobs.OVERLAY_ENTRY.pack(0x501, 0x1000, 8), sections, names, 1)
    with pytest.raises(tables.BlobError):
        blobs.decode_overlay_table(blobs.OVERLAY_ENTRY.pack(0x5FF, 0x1000, 8), sections, names, 1)


def test_the_command_writes_the_span_list_of_each_version(tmp_path: Path) -> None:
    (tmp_path / "dump").write_bytes(build_image())
    (tmp_path / "cakeunbake.toml").write_text('[project]\nconsole = "ps2"\n[[version]]\nname = "t"\ndump = "dump"\n')
    assert main(["--project", str(tmp_path), "ps2-blobs", "--version", "t"]) == 0
    rows = json.loads((tmp_path / "build" / "t" / "blobs-decoded.json").read_text())
    assert rows
    assert all({"start", "end", "name", "kind", "exact"} == set(row) for row in rows)
