"""The ECOFF symbolic header of a `.mdebug` section and every table it points at, from the public ECOFF layouts."""

from __future__ import annotations

import struct
from typing import Any, NamedTuple

from cakeunbake_ps2.tables import Span, need, pad_check, records, roundtrip, string_starts, strings

HDRR = struct.Struct("<HH23I")
DENSE = struct.Struct("<II")
PDR = struct.Struct("<7IIIHHIII")
LOCAL_SYMBOL = struct.Struct("<III")
EXTERNAL_SYMBOL = struct.Struct("<HHIII")
FILE_DESCRIPTOR = struct.Struct("<10I2H4I3I")
RELATIVE_FILE = struct.Struct("<I")
AUX = struct.Struct("<I")
OPTIONAL = struct.Struct("<II")
HDRR_MAGIC = 0x7009

NIBBLE_BITS, NIBBLE_MASK = 4, 15
ESCAPE = 8  # the delta nibble that says a 16 bit delta follows
ESCAPE_BYTES = 3
ESCAPE_HEAD = ESCAPE << NIBBLE_BITS
WIDE_DELTA = struct.Struct(">h")
NO_NAME = 0xFFFFFFFF

SECTION = "mdebug"


class Header(NamedTuple):
    """The symbolic header: a count and a file offset for each table."""

    magic: int
    stamp: int
    line_entries: int
    line_bytes: int
    line_offset: int
    dense_count: int
    dense_offset: int
    procedure_count: int
    procedure_offset: int
    symbol_count: int
    symbol_offset: int
    optional_count: int
    optional_offset: int
    aux_count: int
    aux_offset: int
    local_string_bytes: int
    local_string_offset: int
    external_string_bytes: int
    external_string_offset: int
    file_count: int
    file_offset: int
    relative_count: int
    relative_offset: int
    external_count: int
    external_offset: int


class FileRecord(NamedTuple):
    """One file descriptor: the slice of every table that belongs to a source file."""

    address: int
    name: int
    string_base: int
    string_bytes: int
    symbol_base: int
    symbol_count: int
    line_base: int
    line_count: int
    optional_base: int
    optional_count: int
    procedure_base: int
    procedure_count: int
    aux_base: int
    aux_count: int
    relative_base: int
    relative_count: int
    bits: int
    line_offset: int
    line_bytes: int


class Procedure(NamedTuple):
    """One procedure descriptor."""

    address: int
    symbol: int
    line: int
    register_mask: int
    register_offset: int
    optional: int
    float_mask: int
    float_offset: int
    frame_offset: int
    frame_register: int
    return_register: int
    first_line: int
    last_line: int
    line_offset: int


def decode_lines(name: str, raw: bytes) -> list[tuple[int, int, bool]]:
    """The line number stream: a signed delta nibble and a count nibble, or an escape and a 16 bit delta."""
    tokens: list[tuple[int, int, bool]] = []
    at = 0
    while at < len(raw):
        delta, count = raw[at] >> NIBBLE_BITS, (raw[at] & NIBBLE_MASK) + 1
        if delta == ESCAPE:
            need(at + ESCAPE_BYTES <= len(raw), f"{name}: an escaped delta runs past the stream")
            tokens.append((count, WIDE_DELTA.unpack_from(raw, at + 1)[0], True))
            at += ESCAPE_BYTES
        else:
            signed = delta - (NIBBLE_MASK + 1) if delta > ESCAPE else delta
            tokens.append((count, signed, False))
            at += 1
    return roundtrip(name, raw, tokens, _encode_lines)


def _encode_lines(tokens: list[tuple[int, int, bool]]) -> bytes:
    out = bytearray()
    for count, delta, escaped in tokens:
        if escaped:
            out += bytes([ESCAPE_HEAD | (count - 1)]) + WIDE_DELTA.pack(delta)
        else:
            out.append(((delta & NIBBLE_MASK) << NIBBLE_BITS) | (count - 1))
    return bytes(out)


def _layouts(header: Header) -> list[tuple[str, int, int, struct.Struct | None]]:
    """Each table as its name, file offset, byte size and record layout, None for a stream of bytes."""
    h = header
    counted = [
        ("dense numbers", h.dense_offset, h.dense_count, DENSE),
        ("procedures", h.procedure_offset, h.procedure_count, PDR),
        ("local symbols", h.symbol_offset, h.symbol_count, LOCAL_SYMBOL),
        ("optimization", h.optional_offset, h.optional_count, OPTIONAL),
        ("auxiliary", h.aux_offset, h.aux_count, AUX),
        ("files", h.file_offset, h.file_count, FILE_DESCRIPTOR),
        ("relative files", h.relative_offset, h.relative_count, RELATIVE_FILE),
        ("external symbols", h.external_offset, h.external_count, EXTERNAL_SYMBOL),
    ]
    return [
        ("lines", h.line_offset, h.line_bytes, None),
        ("local strings", h.local_string_offset, h.local_string_bytes, None),
        ("external strings", h.external_string_offset, h.external_string_bytes, None),
        *((name, offset, count * layout.size, layout) for name, offset, count, layout in counted),
    ]


def _table(name: str, chunk: bytes, layout: struct.Struct | None) -> list[Any]:
    title = f"{SECTION} {name}"
    if layout is not None:
        return records(title, chunk, layout)
    if name == "lines":
        return decode_lines(title, chunk)
    return strings(title, chunk)


def decode_mdebug(raw: bytes, base: int) -> list[Span]:
    """The spans of a `.mdebug` section as file offsets, `base` the offset of the section."""
    need(len(raw) >= HDRR.size, "mdebug: shorter than its header")
    fields = roundtrip("mdebug header", raw[: HDRR.size], HDRR.unpack_from(raw), lambda found: HDRR.pack(*found))
    header = Header(*fields)
    need(header.magic == HDRR_MAGIC, "mdebug: bad magic")
    spans = [Span("mdebug header", base, base + HDRR.size, "ecoff-header")]
    tables: dict[str, list[Any]] = {}
    for name, offset, size, layout in _layouts(header):
        if size == 0:
            continue
        low = offset - base
        need(low >= HDRR.size and low + size <= len(raw), f"mdebug {name}: outside the section")
        tables[name] = _table(name, raw[low : low + size], layout)
        spans.append(Span(f"{SECTION} {name}", offset, offset + size, "ecoff-" + name.replace(" ", "-")))
    check_references(header, tables)
    return pad_check(raw, base, spans, SECTION)


def check_references(header: Header, tables: dict[str, list[Any]]) -> None:
    """Every cross reference of the ECOFF tables: counts, string offsets and index ranges."""
    files = [FileRecord(*row) for row in tables.get("files", [])]
    totals = (
        ("procedure", sum(f.procedure_count for f in files), header.procedure_count),
        ("symbol", sum(f.symbol_count for f in files), header.symbol_count),
        ("auxiliary", sum(f.aux_count for f in files), header.aux_count),
    )
    for what, found, expected in totals:
        need(found == expected, f"mdebug: file {what} counts do not add up to the {what} count")
    for index, record in enumerate(files):
        _check_file(index, record, header, tables)
    external = string_starts(tables.get("external strings", []))
    for index, row in enumerate(tables.get("external symbols", [])):
        _, _, name, _, _ = row
        need(name in external, f"mdebug: external symbol {index} names offset {name} outside the strings")


def _check_file(index: int, record: FileRecord, header: Header, tables: dict[str, list[Any]]) -> None:
    local = string_starts(tables.get("local strings", []))
    symbols = tables.get("local symbols", [])
    procedures = [Procedure(*row) for row in tables.get("procedures", [])]
    title = f"mdebug: file {index}"
    inside = record.relative_count == 0 or record.relative_base + record.relative_count <= header.relative_count
    need(inside, f"{title} relative files outside the table")
    named = record.name == NO_NAME or record.string_base + record.name in local
    need(named, f"{title} name outside the strings")
    need(record.symbol_base + record.symbol_count <= len(symbols), f"{title} symbols outside the symbol table")
    last = record.procedure_base + record.procedure_count
    need(last <= len(procedures), f"{title} procedures outside the procedure table")
    for symbol in symbols[record.symbol_base : record.symbol_base + record.symbol_count]:
        at = symbol[0]
        need(record.string_base + at in local, f"{title} symbol names offset {at} outside the strings")
    for procedure in procedures[record.procedure_base : last]:
        need(procedure.symbol < max(record.symbol_count, 1), f"{title} procedure symbol outside its symbols")
        need(procedure.line_offset <= header.line_bytes, f"{title} procedure line offset past the line stream")
