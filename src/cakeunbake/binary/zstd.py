"""A Zstandard decompressor (RFC 8878) for one frame with no dictionary, as CHD stores a hunk.

The optional content checksum is not read, because CHD checks the CRC of the hunk.
"""

from __future__ import annotations

from typing import Literal, NamedTuple

from cakeunbake.binary.zstdtables import (
    Backward,
    FseTable,
    HuffmanTable,
    ZstdError,
    fse_table,
    huffman_stream,
    read_counts,
    read_tree,
    single_table,
)

__all__ = ["ZstdError", "decompress"]

MAGIC = b"\x28\xb5\x2f\xfd"
ORDER: Literal["little"] = "little"
BYTE = 8
TWO_BITS = 0b11
FIRST_OFFSETS = (1, 4, 8)
SINGLE_SEGMENT, RESERVED_BIT, CHECKSUM_BIT = 0x20, 0x08, 0x04
CONTENT_SHIFT = 6
DICTIONARY_BYTES = (0, 1, 2, 4)
CONTENT_BYTES = (0, 2, 4, 8)
CHECKSUM_BYTES = 4
BLOCK_HEADER = 3
RAW, RUN, COMPRESSED = 0, 1, 2
TREELESS = 3
SIZE_WIDTHS = (10, 10, 14, 18)
HEADER_SIZES = (3, 3, 4, 5)
LITERAL_SHIFT = 4
STREAMS = 4
JUMP_BYTES = 6
LONG_COUNT, LONGEST_COUNT = 128, 255
LONG_COUNT_BASE = 0x7F00
PREDEFINED, SINGLE, DESCRIBED, REPEATED = 0, 1, 2, 3
NEW_OFFSET = 3


class Kind(NamedTuple):
    """One of the three sequence codes: its shift in the modes byte, its limits and its predefined counts."""

    shift: int
    symbols: int
    longest_log: int
    log: int
    counts: str


LITERALS = Kind(6, 36, 9, 6, "4322222222222111222222222321111 1----")
OFFSETS = Kind(4, 32, 8, 5, "111111222111111111111111-----")
MATCHES = Kind(2, 53, 9, 6, "1432222221111111111111111111111111111111111111-------")


def _predefined(kind: Kind) -> FseTable:
    """The predefined table. Each character is one count, and `-` stands for -1."""
    return fse_table([-1 if char == "-" else int(char) for char in kind.counts.replace(" ", "")], kind.log)


def _codes(first: int, extra: str) -> list[tuple[int, int]]:
    """The baseline and extra bits of each length code: `first` plain codes, then ones that widen."""
    out = [(value, 0) for value in range(first)]
    base = first
    for width in extra.split():
        out.append((base, int(width)))
        base += 1 << int(width)
    return out


LITERAL_CODES = _codes(16, "1 1 1 1 2 2 3 3 4 6 7 8 9 10 11 12 13 14 15 16")
MATCH_CODES = [(base + 3, width) for base, width in _codes(32, "1 1 1 1 2 2 3 3 4 4 5 7 8 9 10 11 12 13 14 15 16")]


class Frame:
    """What a block may carry over to the next one of its frame."""

    def __init__(self) -> None:
        """Start with no tables and the three first offsets."""
        self.out = bytearray()
        self.tree: HuffmanTable | None = None
        self.tables: dict[Kind, FseTable] = {}
        self.offsets = list(FIRST_OFFSETS)


def _streams(tree: HuffmanTable, data: bytes, size: int) -> bytes:
    """Literals split into four streams behind a jump table."""
    sizes = [int.from_bytes(data[at : at + 2], ORDER) for at in range(0, JUMP_BYTES, 2)]
    share = (size + STREAMS - 1) // STREAMS
    out = bytearray()
    at = JUMP_BYTES
    for length in sizes:
        out += huffman_stream(tree, data[at : at + length], share)
        at += length
    return bytes(out + huffman_stream(tree, data[at:], size - len(out)))


def _plain_literals(block: bytes, kind: int) -> tuple[bytes, int]:
    """Raw or repeated literals, and the count of bytes the section takes."""
    form = (block[0] >> 2) & TWO_BITS
    header = 1 if not form & 1 else 1 + (form >> 1) + 1
    shift = LITERAL_SHIFT - 1 if header == 1 else LITERAL_SHIFT
    size = int.from_bytes(block[:header], ORDER) >> shift
    if kind == RUN:
        return block[header : header + 1] * size, header + 1
    return block[header : header + size], header + size


def _literals(frame: Frame, block: bytes) -> tuple[bytes, int]:
    """The literals of a compressed block, and the count of bytes the section takes."""
    kind = block[0] & TWO_BITS
    if kind in (RAW, RUN):
        return _plain_literals(block, kind)
    form = (block[0] >> 2) & TWO_BITS
    header, width = HEADER_SIZES[form], SIZE_WIDTHS[form]
    value = int.from_bytes(block[:header], ORDER) >> LITERAL_SHIFT
    size, packed = value & ((1 << width) - 1), value >> width
    body = block[header : header + packed]
    if kind != TREELESS:
        frame.tree, used = read_tree(body)
        body = body[used:]
    if frame.tree is None:
        raise ZstdError("literals reuse a tree that no block made")
    out = _streams(frame.tree, body, size) if form else huffman_stream(frame.tree, body, size)
    return out, header + packed


def _table(frame: Frame, kind: Kind, modes: int, data: bytes) -> tuple[FseTable, int]:
    """The table of one sequence code, and the count of bytes its description takes."""
    mode = (modes >> kind.shift) & TWO_BITS
    used = 0
    if mode == PREDEFINED:
        table = _predefined(kind)
    elif mode == SINGLE:
        table, used = single_table(data[0]), 1
    elif mode == DESCRIBED:
        counts, log, used = read_counts(data, kind.symbols, kind.longest_log)
        table = fse_table(counts, log)
    elif kind in frame.tables:
        table = frame.tables[kind]
    else:
        raise ZstdError("a block repeats a table that no block made")
    frame.tables[kind] = table
    return table, used


def _sequence_count(data: bytes) -> tuple[int, int]:
    first = data[0]
    if first < LONG_COUNT:
        return first, 1
    if first < LONGEST_COUNT:
        return ((first - LONG_COUNT) << BYTE) + data[1], 2
    return int.from_bytes(data[1 : 1 + 2], ORDER) + LONG_COUNT_BASE, 1 + 2


def _offset(frame: Frame, value: int, literal_length: int) -> int:
    """The match offset of an offset value, which may name one of the last three."""
    last = frame.offsets
    if value > NEW_OFFSET:
        frame.offsets = [value - NEW_OFFSET, last[0], last[1]]
        return frame.offsets[0]
    index = value - 1 + (not literal_length)
    if not index:
        return last[0]
    offset = last[index] if index < NEW_OFFSET else last[0] - 1
    frame.offsets = [offset, last[0], last[1] if index > 1 else last[2]]
    return offset


def _copy(out: bytearray, offset: int, length: int) -> None:
    """Append a match, which may overlap what it appends."""
    if not 0 < offset <= len(out):
        raise ZstdError("a match reaches before the start")
    start = len(out) - offset
    if length <= offset:
        out += out[start : start + length]
        return
    pattern = bytes(out[start:])
    out += (pattern * (length // offset + 1))[:length]


def _run_sequences(frame: Frame, tables: list[FseTable], count: int, data: bytes, literals: bytes) -> None:
    stream = Backward(data)
    states = [stream.take(table.log) for table in tables]
    used = 0
    for index in range(count):
        literal_cell, offset_cell, match_cell = (
            table.cells[state] for table, state in zip(tables, states, strict=True)
        )
        value = (1 << offset_cell.symbol) + stream.take(offset_cell.symbol)
        match_base, match_bits = MATCH_CODES[match_cell.symbol]
        match = match_base + stream.take(match_bits)
        literal_base, literal_bits = LITERAL_CODES[literal_cell.symbol]
        length = literal_base + stream.take(literal_bits)
        frame.out += literals[used : used + length]
        used += length
        _copy(frame.out, _offset(frame, value, length), match)
        if index + 1 < count:
            states[0] = literal_cell.base + stream.take(literal_cell.bits)
            states[2] = match_cell.base + stream.take(match_cell.bits)
            states[1] = offset_cell.base + stream.take(offset_cell.bits)
    if stream.position or used > len(literals):
        raise ZstdError("the sequences do not end where they should")
    frame.out += literals[used:]


def _compressed_block(frame: Frame, block: bytes) -> None:
    literals, at = _literals(frame, block)
    count, used = _sequence_count(block[at:])
    at += used
    if not count:
        frame.out += literals
        return
    modes = block[at]
    at += 1
    tables = []
    for kind in (LITERALS, OFFSETS, MATCHES):
        table, used = _table(frame, kind, modes, block[at:])
        tables.append(table)
        at += used
    _run_sequences(frame, tables, count, block[at:], literals)


def _header_size(data: bytes) -> int:
    """The bytes of the frame header, past the magic number."""
    if data[: len(MAGIC)] != MAGIC:
        raise ZstdError("no Zstandard frame")
    descriptor = data[len(MAGIC)]
    single = bool(descriptor & SINGLE_SEGMENT)
    dictionary = DICTIONARY_BYTES[descriptor & TWO_BITS]
    at = len(MAGIC) + 1 + (not single)
    if descriptor & RESERVED_BIT or int.from_bytes(data[at : at + dictionary], ORDER):
        raise ZstdError("a frame with a dictionary or a reserved bit")
    content = CONTENT_BYTES[descriptor >> CONTENT_SHIFT] or int(single)
    return at + dictionary + content


def decompress(data: bytes, size: int) -> bytes:
    """The `size` bytes of the frame at the start of `data`."""
    at = _header_size(data)
    frame = Frame()
    last = False
    while not last:
        header = int.from_bytes(data[at : at + BLOCK_HEADER], ORDER)
        last, kind, length = bool(header & 1), (header >> 1) & TWO_BITS, header >> BLOCK_HEADER
        at += BLOCK_HEADER
        stored = 1 if kind == RUN else length
        block = data[at : at + stored]
        if len(block) != stored or kind > COMPRESSED:
            raise ZstdError("a broken block")
        at += stored
        if kind == COMPRESSED:
            _compressed_block(frame, block)
        else:
            frame.out += block * length if kind == RUN else block
    end = at + (CHECKSUM_BYTES if data[len(MAGIC)] & CHECKSUM_BIT else 0)
    if len(frame.out) != size or end > len(data):
        raise ZstdError(f"the frame holds {len(frame.out)} bytes and not {size}")
    return bytes(frame.out)
