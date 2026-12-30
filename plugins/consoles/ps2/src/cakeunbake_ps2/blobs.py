"""Clean room decoders for the blob bytes of a PS2 ELF, written from the public ELF and ECOFF layouts.

A blob is a byte of the program image that is neither code nor data: the ELF section table, the register info, the
symbolic debug tables, the symbol and string tables, the stab tables, the overlay tables and the padding that aligns
them. Each decoder reads its bytes into fields, checks every cross reference of the fields, writes the fields back and
requires the same bytes.

`cakeunbake ps2-blobs` writes `build/<v>/blobs-decoded.json` for every version of a project.
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path
from typing import NamedTuple

from cakeunbake.project import find_root, load
from cakeunbake_ps2.mdebug import decode_mdebug
from cakeunbake_ps2.tables import PADDING, BlobError, Span, need, records, roundtrip, string_starts, strings

SHT_NULL, SHT_PROGBITS, SHT_SYMTAB, SHT_STRTAB, SHT_NOBITS = 0, 1, 2, 3, 8
SHT_MIPS_REGINFO, SHT_MIPS_DEBUG = 0x70000006, 0x70000005
SHT_OVERLAY_TABLE, SHT_OVERLAY = 0x7FFFF420, 0x7FFFF421
SHF_ALLOC = 2

ELF_HEADER = struct.Struct("<16sHHIIIIIHHHHHH")
PROGRAM_HEADER = struct.Struct("<8I")
SECTION_HEADER = struct.Struct("<10I")
SYMBOL = struct.Struct("<IIIBBH")
STAB = struct.Struct("<IBBHI")
REGINFO = struct.Struct("<6I")
OVERLAY_ENTRY = struct.Struct("<3I")
VU_WORD = struct.Struct("<II")
HEADER_SIZE = ELF_HEADER.size + PROGRAM_HEADER.size
IDENT = b"\x7fELF\x01\x01"  # a 32 bit little endian ELF

SECTION_TABLE = "section table"


class ElfHeader(NamedTuple):
    """The ELF file header."""

    ident: bytes
    type: int
    machine: int
    version: int
    entry: int
    program_offset: int
    section_offset: int
    flags: int
    size: int
    program_entry_size: int
    program_count: int
    section_entry_size: int
    section_count: int
    names_index: int


class Section(NamedTuple):
    """One section header."""

    name: int
    type: int
    flags: int
    address: int
    offset: int
    size: int
    link: int
    info: int
    align: int
    entry_size: int

    def bytes_of(self, image: bytes) -> bytes:
        """The bytes of this section in the image."""
        return image[self.offset : self.offset + self.size]


def decode_elf_header(raw: bytes) -> ElfHeader:
    """The file header, refused unless it is a 32 bit little endian ELF of the standard record sizes."""
    header = ElfHeader(*ELF_HEADER.unpack_from(raw))
    need(header.ident.startswith(IDENT), "elf header: not a 32 bit little endian ELF")
    sizes = (header.size, header.program_entry_size, header.section_entry_size)
    need(sizes == (ELF_HEADER.size, PROGRAM_HEADER.size, SECTION_HEADER.size), "elf header: sizes")
    roundtrip("elf header", raw[: ELF_HEADER.size], header, lambda found: ELF_HEADER.pack(*found))
    return header


def section_table(raw: bytes, header: ElfHeader) -> list[Section]:
    """Every section header of the image."""
    end = header.section_offset + header.section_count * SECTION_HEADER.size
    need(end <= len(raw), "section table: runs past the image")
    return [Section(*row) for row in records(SECTION_TABLE, raw[header.section_offset : end], SECTION_HEADER)]


def decode_symtab(name: str, raw: bytes, names: bytes) -> None:
    """A symbol table, every name offset the start of a string of its string table."""
    parts = strings(f"{name} names", names)
    starts = string_starts(parts)
    for index, row in enumerate(records(name, raw, SYMBOL)):
        offset = row[0]
        unnamed = not parts and offset == 0
        named = offset in starts or unnamed
        need(named, f"{name}: symbol {index} names offset {offset} outside a string")


def decode_stab(name: str, raw: bytes, names: bytes, linked: bool) -> None:
    """A stab table. Name offsets of a table linked to its strings must start one of them."""
    starts = string_starts(strings(f"{name} names", names))
    for index, row in enumerate(records(name, raw, STAB)):
        offset = row[0]
        if linked and offset:
            need(offset in starts, f"{name}: entry {index} names offset {offset} outside a string")


def decode_vu(name: str, raw: bytes) -> list[tuple[int, int]]:
    """Overlay bytes as 64 bit VU instruction words, each a lower and an upper half."""
    need(len(raw) % VU_WORD.size == 0, f"{name}: not a whole count of 8 byte instruction words")
    return [(lower, upper) for lower, upper in records(name, raw, VU_WORD)]


def section_bytes(raw: bytes, sections: list[Section], index: int) -> bytes:
    """The bytes of the section a link field names."""
    need(0 < index < len(sections), f"section link {index} outside the table")
    return sections[index].bytes_of(raw)


def decode_overlay_table(raw: bytes, sections: list[Section], image: bytes, own: int) -> None:
    """Entries of a name address, a vma and a size, each name address inside the overlay string table."""
    rows = records("overlay table", raw, OVERLAY_ENTRY)
    address = sections[own].address
    tables = [s for s in sections if s.type == SHT_STRTAB and s.address == address]
    need(tables, "overlay table: no overlay string table at its address")
    for table in tables:
        starts = string_starts(strings("overlay names", table.bytes_of(image)))
        if all(row[0] - table.address in starts for row in rows):
            return
    raise BlobError("overlay table: a name address is outside the overlay string table")


def _decode_section(raw: bytes, sections: list[Section], index: int, label: str) -> list[Span]:
    """The verified spans of one section that holds no loaded code or data."""
    section = sections[index]
    chunk = section.bytes_of(raw)
    if section.type == SHT_MIPS_DEBUG:
        return decode_mdebug(chunk, section.offset)
    if section.type == SHT_MIPS_REGINFO:
        records(label, chunk, REGINFO)
        kind = "mips-reginfo"
    elif section.type == SHT_SYMTAB:
        decode_symtab(label, chunk, section_bytes(raw, sections, section.link))
        kind = "elf-symbols"
    elif section.type == SHT_STRTAB:
        strings(label, chunk)
        kind = "elf-strings"
    elif section.type == SHT_PROGBITS and label == ".stab":
        decode_stab(label, chunk, section_bytes(raw, sections, section.link), section.link != 0)
        kind = "stab"
    elif section.type == SHT_OVERLAY_TABLE:
        decode_overlay_table(chunk, sections, raw, index)
        kind = "overlay-table"
    elif section.type == SHT_OVERLAY:
        decode_vu(label, chunk)
        kind = "overlay-vu"
    else:
        raise BlobError(f"section {label}: no decoder for type {section.type:#x}")
    return [Span(label, section.offset, section.offset + section.size, kind)]


def fill_padding(raw: bytes, spans: list[Span], claimed: list[tuple[int, int]]) -> list[Span]:
    """Add the zero padding between the decoded spans and the loaded sections, and require no byte unaccounted."""
    out = list(spans)
    at = 0
    for start, end in [*sorted([(s.start, s.end) for s in spans] + claimed), (len(raw), len(raw))]:
        need(start >= at, f"blobs: two ranges overlap at {start:#x}")
        if start > at:
            need(not any(raw[at:start]), f"blobs: bytes {at:#x} to {start:#x} are neither decoded nor zero padding")
            out.append(Span(PADDING, at, start, PADDING))
        at = end
    return sorted(out, key=lambda s: (s.start, s.end))


def decode(raw: bytes) -> list[Span]:
    """Every verified blob span of the image, as spans over file offsets, sorted."""
    header = decode_elf_header(raw)
    sections = section_table(raw, header)
    need(header.program_offset == ELF_HEADER.size, "program header: not right after the ELF header")
    end = header.program_offset + header.program_count * PROGRAM_HEADER.size
    records("program headers", raw[header.program_offset : end], PROGRAM_HEADER)
    names = sections[header.names_index].bytes_of(raw)
    table_end = header.section_offset + header.section_count * SECTION_HEADER.size
    spans = [Span(SECTION_TABLE, header.section_offset, table_end, "elf-section-table")]
    claimed = [(0, HEADER_SIZE)]
    for index, section in enumerate(sections):
        label = names[section.name : names.index(b"\0", section.name)].decode("ascii")  # refused when unterminated
        if section.type in (SHT_NULL, SHT_NOBITS):
            continue
        if section.flags & SHF_ALLOC and section.type == SHT_PROGBITS:
            claimed.append((section.offset, section.offset + section.size))
            continue
        spans.extend(_decode_section(raw, sections, index, label))
    return fill_padding(raw, spans, claimed)


# @PersistentWrite: build/<v>/blobs-decoded.json is the span list `cakeunbake report` reads
def _command(args: argparse.Namespace) -> int:
    project = load(Path(args.project) if args.project else find_root(Path.cwd()))
    for version in project.version(args.version):
        spans = decode(version.dump.read_bytes())
        out = project.build / version.name / "blobs-decoded.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps([span.as_json() for span in spans], indent=1) + "\n")
        covered = sum(span.end - span.start for span in spans)
        sys.stdout.write(f"blobs {version.name}: {len(spans)} spans, {covered} bytes\n")
    return 0


def add_command(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add `ps2-blobs` to the `cakeunbake` command."""
    command = subparsers.add_parser("ps2-blobs", help="phase 0: decode the blob bytes of each PS2 ELF")
    command.add_argument("--version", dest="version", help="one version of the project")
    command.set_defaults(run=_command)
