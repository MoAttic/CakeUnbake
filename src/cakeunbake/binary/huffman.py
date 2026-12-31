"""Bits read from the top of each byte, and the canonical Huffman trees of CHD: of its hunk map and its `huff` codec."""

from __future__ import annotations

from collections import Counter

WINDOW_BYTES = 8
WINDOW_BITS = 64
BYTE = 8
LONGEST_CODE = 32
SMALL_CODES = 24
SMALL_BITS = 6
SMALL_FIELD = 3
SMALL_SKIP = 7
ESCAPE_BASE = 2
RLE_BASE = 3
BYTE_CODES = 256
BYTE_BITS = 16
LONG_RUN_AFTER = 9


class BitError(ValueError):
    """A bit stream or a code tree that does not hold what it must."""


class BitReader:
    """Bits of a byte string from the top down. Past the end it reads zeros, which `check` refuses."""

    def __init__(self, data: bytes) -> None:
        """Start at the first bit."""
        self.data = data
        self.position = 0

    def peek(self, bits: int) -> int:
        """The next bits, at most 57, without taking them."""
        at = self.position // BYTE
        word = int.from_bytes(self.data[at : at + WINDOW_BYTES].ljust(WINDOW_BYTES, b"\0"), "big")
        return (word >> (WINDOW_BITS - (self.position % BYTE) - bits)) & ((1 << bits) - 1)

    def take(self, bits: int) -> int:
        """The next bits as a number."""
        if not bits:
            return 0
        value = self.peek(bits)
        self.position += bits
        return value

    def signed(self, bits: int) -> int:
        """The next bits as a two's complement number."""
        value = self.take(bits)
        return value - (1 << bits) if bits and value >> (bits - 1) else value

    def zeros(self) -> int:
        """The count of zero bits before the next one bit, which is taken too."""
        count = 0
        while not (word := self.peek(LONGEST_CODE)):
            count += LONGEST_CODE
            self.position += LONGEST_CODE
            self.check()
        lead = LONGEST_CODE - word.bit_length()
        self.position += lead + 1
        return count + lead

    def align(self) -> None:
        """Move to the next whole byte."""
        self.position = (self.position + BYTE - 1) // BYTE * BYTE

    def check(self) -> None:
        """Refuse a read past the end."""
        if self.position > len(self.data) * WINDOW_BYTES:
            raise BitError("the bit stream ends too early")


class Tree:
    """A canonical Huffman code from the length of each symbol, longest codes first."""

    def __init__(self, lengths: list[int], longest: int) -> None:
        """Assign the codes and lay out one lookup slot for each prefix."""
        if max(lengths) > longest:
            raise BitError("a Huffman code is longer than its tree allows")
        histogram = Counter(lengths)
        current, starts = 0, {}
        for size in range(LONGEST_CODE, 0, -1):
            starts[size] = current
            current = (current + histogram[size]) >> 1
        self.longest = longest
        self.lookup: list[tuple[int, int]] = [(0, 0)] * (1 << longest)
        for symbol, size in enumerate(lengths):
            if size:
                shift = longest - size
                first, end = starts[size] << shift, (starts[size] + 1) << shift
                self.lookup[first:end] = [(symbol, size)] * (end - first)
                starts[size] += 1

    def decode(self, reader: BitReader) -> int:
        """The next symbol."""
        symbol, size = self.lookup[reader.peek(self.longest)]
        if not size:
            raise BitError("bits that name no Huffman code")
        reader.position += size
        return symbol


def run_length_tree(reader: BitReader, codes: int, longest: int, field: int) -> Tree:
    """A tree whose code lengths are stored as numbers of `field` bits with runs, as the hunk map has it."""
    lengths: list[int] = []
    while len(lengths) < codes:
        value = reader.take(field)
        if value != 1:
            lengths.append(value)
            continue
        value = reader.take(field)
        lengths += [1] if value == 1 else [value] * (reader.take(field) + RLE_BASE)
    if len(lengths) != codes:
        raise BitError("the code lengths run past the last symbol")
    return Tree(lengths, longest)


def _small_tree(reader: BitReader) -> Tree:
    """The tree that codes the lengths of the byte tree."""
    lengths = [0] * SMALL_CODES
    lengths[0] = reader.take(SMALL_FIELD)
    start = reader.take(SMALL_FIELD) + 1
    count = 0
    for index in range(1, SMALL_CODES):
        if index >= start and count != SMALL_SKIP:
            count = reader.take(SMALL_FIELD)
            lengths[index] = 0 if count == SMALL_SKIP else count
    return Tree(lengths, SMALL_BITS)


def _byte_tree(reader: BitReader) -> Tree:
    """The tree of the 256 byte values, its lengths coded by a small tree."""
    small = _small_tree(reader)
    run_bits = (BYTE_CODES - LONG_RUN_AFTER).bit_length()
    lengths: list[int] = []
    last = 0
    while len(lengths) < BYTE_CODES:
        value = small.decode(reader)
        if value:
            last = value - 1
            lengths.append(last)
            continue
        count = reader.take(SMALL_FIELD) + ESCAPE_BASE
        if count == SMALL_SKIP + ESCAPE_BASE:
            count += reader.take(run_bits)
        lengths += [last] * min(count, BYTE_CODES - len(lengths))
    return Tree(lengths, BYTE_BITS)


def decode_bytes(data: bytes, size: int) -> bytes:
    """A `huff` block: its own tree, then `size` coded bytes."""
    reader = BitReader(data)
    tree = _byte_tree(reader)
    out = bytes(tree.decode(reader) for _ in range(size))
    reader.check()
    return out
