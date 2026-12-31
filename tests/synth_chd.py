"""CHD version 5 files made in memory, with the encoders of each codec that the reader tests need."""

from __future__ import annotations

import binascii
import io
import lzma
import struct
import zlib
from collections.abc import Callable
from typing import Any

SECTOR, SUBCODE = 2352, 96
FRAME = SECTOR + SUBCODE
NONE, SAME = 4, 5
AGAIN, NEXT = 9, 10
Packer = Callable[[bytes], bytes]
Tags = list[tuple[bytes, bytes]]


class Bits:
    """Bits written from the top of each byte."""

    def __init__(self) -> None:
        self.text = ""

    def add(self, value: int, width: int) -> None:
        self.text += format(value & ((1 << width) - 1), f"0{width}b")

    def align(self) -> None:
        self.text += "0" * (-len(self.text) % 8)

    def bytes(self) -> bytes:
        self.align()
        return int(self.text or "0", 2).to_bytes(len(self.text) // 8, "big")


def deflate(data: bytes) -> bytes:
    packer = zlib.compressobj(9, zlib.DEFLATED, -15)
    return packer.compress(data) + packer.flush()


def lzma_raw(data: bytes) -> bytes:
    filters = [{"id": lzma.FILTER_LZMA1, "dict_size": 1 << 12, "lc": 3, "lp": 0, "pb": 2}]
    return lzma.compress(data, lzma.FORMAT_RAW, filters=filters)


def zstd_raw(data: bytes) -> bytes:
    """A frame of one raw block."""
    return b"\x28\xb5\x2f\xfd\x00\x00" + ((len(data) << 3) | 1).to_bytes(3, "little") + data


def huff(data: bytes) -> bytes:
    """A `huff` block whose 256 codes are all 8 bits long, so each byte is its own code."""
    bits = Bits()
    bits.add(1, 3)  # the small tree: symbol 0 has 1 bit
    bits.add(7, 3)  # lengths follow from symbol 8
    for length in (0, 1, 7):  # symbol 8 has none, symbol 9 has 1 bit, then stop
        bits.add(length, 3)
    bits.add(1, 1)  # symbol 9: a length of 8
    bits.add(0, 1)  # repeat it 255 times
    bits.add(7, 3)
    bits.add(255 - 9, 8)
    for byte in data:
        bits.add(byte, 8)
    return bits.bytes()


def flac_frame(pairs: list[tuple[int, int]]) -> bytes:
    """One verbatim stereo frame."""
    bits = Bits()
    for value, width in ((0x3FFE, 14), (0, 2), (7, 4), (9, 4), (1, 4), (4, 3), (0, 1), (0, 8)):
        bits.add(value, width)
    bits.add(len(pairs) - 1, 16)
    bits.add(0, 8)
    for channel in range(2):
        bits.add(1 << 1, 8)
        for pair in pairs:
            bits.add(pair[channel], 16)
    bits.align()
    bits.add(0, 16)
    return bits.bytes()


def cd_block(codec: Packer, sectors: bytes, subcode: bytes, marks: int = 0, sub_codec: Packer = deflate) -> bytes:
    """A CD hunk of one general codec."""
    frames = len(sectors) // SECTOR
    packed = codec(sectors)
    head = marks.to_bytes((frames + 7) // 8, "little") + len(packed).to_bytes(2, "big")
    return head + packed + sub_codec(subcode)


def _metadata(entries: Tags, at: int) -> bytes:
    out = bytearray()
    for index, (tag, data) in enumerate(entries):
        at_next = at + len(out) + 16 + len(data) if index + 1 < len(entries) else 0
        out += tag + b"\x01" + len(data).to_bytes(3, "big") + at_next.to_bytes(8, "big") + data
    return bytes(out)


def _map(entries: list[tuple[int, int, int, int]], first: int) -> bytes:
    """A compressed map whose tree gives each of the 16 kinds 4 bits."""
    bits = Bits()
    for _ in range(16):
        bits.add(4, 4)
    for kind, _, _, _ in entries:
        bits.add(kind, 4)
    for kind, offset, length, crc in entries:
        if kind == SAME:
            bits.add(offset, 16)
        if kind in (SAME, AGAIN, NEXT):
            continue
        if kind < NONE:
            bits.add(length, 24)
        bits.add(crc, 16)
    packed = b"".join(
        bytes([min(kind, SAME)]) + length.to_bytes(3, "big") + offset.to_bytes(6, "big") + crc.to_bytes(2, "big")
        for kind, offset, length, crc in entries
    )
    body = bits.bytes()
    head = struct.pack(">I6sHBBBx", len(body), first.to_bytes(6, "big"), binascii.crc_hqx(packed, 0xFFFF), 24, 16, 16)
    return head + body


def _file(codecs: list[bytes], shape: tuple[int, int, int], body: bytes, table: bytes, tags: Tags) -> io.BytesIO:
    """The file of one unit size, hunk size and hunk count."""
    unit, hunk, count = shape
    map_at = 124 + len(body)
    meta_at = map_at + len(table)
    names = b"".join(codecs).ljust(16, b"\0")
    head = struct.pack(">8sII16sQQQII", b"MComprHD", 124, 5, names, count * hunk, map_at, meta_at, hunk, unit)
    return io.BytesIO(head + bytes(60) + body + table + _metadata(tags, meta_at))


def compressed(codecs: list[bytes], unit: int, hunks: list[tuple[Any, ...]], tags: Tags) -> io.BytesIO:
    """A compressed CHD. Each hunk is `(codec index, block, plain)`, `(NONE, plain)` or `(SAME, source)`.

    `(AGAIN, source)` and `(NEXT, source)` name the source the map type implies.
    """
    body = bytearray()
    entries = []
    size = 0
    for spec in hunks:
        kind = spec[0]
        if kind in (SAME, AGAIN, NEXT):
            entries.append((kind, spec[1], 0, 0))
            continue
        block, plain = spec[1], spec[-1]
        size = len(plain)
        entries.append((kind, 124 + len(body), len(block), binascii.crc_hqx(plain, 0xFFFF)))
        body += block
    return _file(codecs, (unit, size, len(hunks)), bytes(body), _map(entries, 124), tags)


def uncompressed(unit: int, hunks: list[bytes], tags: Tags) -> io.BytesIO:
    """An uncompressed CHD. An empty hunk is one of zeros that is not stored."""
    size = max(len(one) for one in hunks)
    body = bytearray(size - 124)
    table = bytearray()
    for one in hunks:
        table += ((124 + len(body)) // size if one else 0).to_bytes(4, "big")
        body += one
    return _file([], (unit, size, len(hunks)), bytes(body), bytes(table), tags)


def cd_track(number: int, kind: str, frames: int) -> tuple[bytes, bytes]:
    text = f"TRACK:{number} TYPE:{kind} SUBTYPE:NONE FRAMES:{frames} PREGAP:0 PGTYPE:MODE1 PGSUB:NONE POSTGAP:0"
    return b"CHT2", text.encode() + b"\0"
