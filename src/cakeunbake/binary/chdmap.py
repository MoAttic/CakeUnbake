"""The header and the hunk map of a CHD version 5 file."""

from __future__ import annotations

import binascii
import struct
from typing import BinaryIO, NamedTuple

from cakeunbake.binary.huffman import BitReader, Tree, run_length_tree

MAGIC = b"MComprHD"
HEADER = struct.Struct(">8sII4s4s4s4sQQQII20s20s20s")
VERSION = 5
MAP_HEADER = struct.Struct(">I6sHBBB1x")
NO_CODEC = bytes(4)
CRC_SEED = 0xFFFF
SYMBOLS, SYMBOL_BITS, SYMBOL_FIELD = 16, 8, 4
CRC_BITS = 16
LENGTH_BYTES, OFFSET_BYTES, CRC_BYTES = 3, 6, 2
PLAIN_ENTRY = 4

UNPACKED, SAME = 4, 5
SHORT_RUN, LONG_RUN, SELF_AGAIN, SELF_NEXT = 7, 8, 9, 10
SHORT_RUN_BASE, LONG_RUN_BASE, LONG_RUN_SHIFT = 2, 18, 4
ZERO = 100
"""A hunk of zeros that an uncompressed file does not store."""


class ChdError(ValueError):
    """A file that is no CHD version 5 this reader takes, or one whose bytes are wrong."""


class Header(NamedTuple):
    """The fields of the file header."""

    codecs: tuple[bytes, ...]
    logical: int
    map_at: int
    meta_at: int
    hunk: int
    unit: int
    raw_sha1: str


class Hunk(NamedTuple):
    """Where a hunk lies: a codec index or a kind, the file offset or source hunk, the length and the CRC."""

    kind: int
    offset: int
    length: int
    crc: int


def read_header(stream: BinaryIO) -> Header:
    """The header at the start of the file."""
    stream.seek(0)
    raw = stream.read(HEADER.size)
    if len(raw) != HEADER.size or raw[: len(MAGIC)] != MAGIC:
        raise ChdError("no CHD file")
    _, length, version, *codecs, logical, map_at, meta_at, hunk, unit, raw_sha1, _, parent = HEADER.unpack(raw)
    if (version, length) != (VERSION, HEADER.size):
        raise ChdError(f"CHD version {version}, and only version {VERSION} is read")
    if any(parent):
        raise ChdError("a CHD that needs its parent file")
    if not hunk or not unit or hunk % unit:
        raise ChdError("hunks that hold no whole units")
    return Header(tuple(codecs), logical, map_at, meta_at, hunk, unit, raw_sha1.hex())


def _kinds(reader: BitReader, tree: Tree, count: int) -> list[int]:
    """The kind of each hunk, with runs expanded."""
    kinds: list[int] = []
    last = 0
    while len(kinds) < count:
        symbol = tree.decode(reader)
        repeat = 1
        if symbol == SHORT_RUN:
            repeat += SHORT_RUN_BASE + tree.decode(reader)
        elif symbol == LONG_RUN:
            high = tree.decode(reader) << LONG_RUN_SHIFT
            repeat += LONG_RUN_BASE + high + tree.decode(reader)
        else:
            last = symbol
        kinds += [last] * repeat
    return kinds[:count]


class _Widths(NamedTuple):
    """The bit widths of a compressed map, and the file offset of its first hunk."""

    first: int
    length: int
    source: int


def _entries(reader: BitReader, kinds: list[int], widths: _Widths, hunk: int) -> list[Hunk]:
    at, source = widths.first, 0
    out: list[Hunk] = []
    for kind in kinds:
        if kind <= UNPACKED:
            length = hunk if kind == UNPACKED else reader.take(widths.length)
            out.append(Hunk(kind, at, length, reader.take(CRC_BITS)))
            at += length
            continue
        if kind == SAME:
            source = reader.take(widths.source)
        elif kind in (SELF_AGAIN, SELF_NEXT):
            source += kind - SELF_AGAIN
        else:
            raise ChdError(f"a hunk of kind {kind}, which needs a parent file")
        out.append(Hunk(SAME, source, 0, 0))
    return out


def _packed(entries: list[Hunk]) -> bytes:
    """The map as its CRC sees it."""
    return b"".join(
        bytes([entry.kind])
        + entry.length.to_bytes(LENGTH_BYTES, "big")
        + entry.offset.to_bytes(OFFSET_BYTES, "big")
        + entry.crc.to_bytes(CRC_BYTES, "big")
        for entry in entries
    )


def _compressed_map(stream: BinaryIO, header: Header, count: int) -> list[Hunk]:
    stream.seek(header.map_at)
    size, first, crc, length_bits, self_bits, _ = MAP_HEADER.unpack(stream.read(MAP_HEADER.size))
    reader = BitReader(stream.read(size))
    tree = run_length_tree(reader, SYMBOLS, SYMBOL_BITS, SYMBOL_FIELD)
    widths = _Widths(int.from_bytes(first, "big"), length_bits, self_bits)
    entries = _entries(reader, _kinds(reader, tree, count), widths, header.hunk)
    reader.check()
    if binascii.crc_hqx(_packed(entries), CRC_SEED) != crc:
        raise ChdError("the hunk map fails its CRC")
    return entries


def _plain_map(stream: BinaryIO, header: Header, count: int) -> list[Hunk]:
    """The map of an uncompressed file: the position of each hunk, counted in hunks."""
    stream.seek(header.map_at)
    raw = stream.read(count * PLAIN_ENTRY)
    if len(raw) != count * PLAIN_ENTRY:
        raise ChdError("the hunk map ends too early")
    positions = [int.from_bytes(raw[at : at + PLAIN_ENTRY], "big") for at in range(0, len(raw), PLAIN_ENTRY)]
    return [Hunk(UNPACKED, at * header.hunk, header.hunk, -1) if at else Hunk(ZERO, 0, 0, -1) for at in positions]


def read_map(stream: BinaryIO, header: Header) -> list[Hunk]:
    """One entry for each hunk."""
    count = (header.logical + header.hunk - 1) // header.hunk
    if header.codecs[0] == NO_CODEC:
        return _plain_map(stream, header, count)
    return _compressed_map(stream, header, count)
