"""The entropy tables of Zstandard (RFC 8878): the backward bit stream, FSE tables and the Huffman tree of literals."""

from __future__ import annotations

from typing import NamedTuple

WINDOW_BYTES = 8
BYTE = 8
SPREAD_SHIFT = 3
NIBBLE_MASK = 0x0F
LOG_BITS, LOG_BASE = 4, 5
WEIGHT_LOG = 6
WEIGHT_SYMBOLS = 12
DIRECT_WEIGHTS = 128
DIRECT_BASE = 127
MOST_WEIGHTS = 255
LONGEST_LITERAL = 11
NIBBLE = 4
REPEAT_BITS, REPEAT_MORE = 2, 3


class ZstdError(ValueError):
    """Bytes that are no Zstandard frame this reader takes."""


class Backward:
    """A bit stream read from its last byte down to its first. The top set bit of the last byte marks the start."""

    def __init__(self, data: bytes) -> None:
        """Find the start mark."""
        if not data or not data[-1]:
            raise ZstdError("a bit stream with no start mark")
        self.data = data
        self.position = (len(data) - 1) * WINDOW_BYTES + data[-1].bit_length() - 1

    def peek(self, bits: int) -> int:
        """The next bits, with zeros below the first byte."""
        low = self.position - bits
        at = max(low, 0) // BYTE
        word = int.from_bytes(self.data[at : at + WINDOW_BYTES], "little")
        word = word >> (low - at * BYTE) if low >= 0 else word << -low
        return word & ((1 << bits) - 1)

    def take(self, bits: int) -> int:
        """The next bits as a number."""
        value = self.peek(bits)
        self.position -= bits
        return value


class Cell(NamedTuple):
    """One state of an FSE table: its symbol, and how the next state is read."""

    symbol: int
    bits: int
    base: int


class FseTable(NamedTuple):
    """An FSE decoding table of `1 << log` states."""

    log: int
    cells: list[Cell]


def fse_table(counts: list[int], log: int) -> FseTable:
    """The table of normalized counts. A count of -1 is a symbol rarer than one state."""
    size = 1 << log
    symbols = [0] * size
    high = size - 1
    upcoming = [abs(count) for count in counts]
    for symbol, count in enumerate(counts):
        if count < 0:
            symbols[high] = symbol
            high -= 1
    step, position = (size >> 1) + (size >> SPREAD_SHIFT) + REPEAT_MORE, 0
    for symbol, count in enumerate(counts):
        for _ in range(count):
            symbols[position] = symbol
            position = (position + step) % size
            while position > high:
                position = (position + step) % size
    cells = []
    for symbol in symbols:
        state = upcoming[symbol]
        upcoming[symbol] += 1
        bits = log - state.bit_length() + 1
        cells.append(Cell(symbol, bits, (state << bits) - size))
    return FseTable(log, cells)


def single_table(symbol: int) -> FseTable:
    """The table of a symbol that repeats."""
    return FseTable(0, [Cell(symbol, 0, 0)])


class _Forward:
    """Bits from the bottom of each byte, for the description of a table."""

    def __init__(self, data: bytes) -> None:
        self.value = int.from_bytes(data, "little")
        self.position = 0

    def peek(self, bits: int) -> int:
        return (self.value >> self.position) & ((1 << bits) - 1)

    def take(self, bits: int) -> int:
        value = self.peek(bits)
        self.position += bits
        return value


def _zero_run(reader: _Forward) -> int:
    """The zero counts that follow a zero count."""
    total = 0
    while True:
        more = reader.take(REPEAT_BITS)
        total += more
        if more != REPEAT_MORE:
            return total


def read_counts(data: bytes, symbols: int, longest_log: int) -> tuple[list[int], int, int]:
    """A table description: the normalized counts, the table log and the count of bytes read."""
    reader = _Forward(data[: symbols * 2 + WINDOW_BYTES])
    log = reader.take(LOG_BITS) + LOG_BASE
    if log > longest_log:
        raise ZstdError("a table with too many states")
    remaining, threshold, width = (1 << log) + 1, 1 << log, log + 1
    counts: list[int] = []
    while remaining > 1 and len(counts) < symbols:
        short = 2 * threshold - 1 - remaining
        value = reader.peek(width - 1)
        if value < short:
            reader.position += width - 1
        else:
            value = reader.take(width)
            value -= short if value >= threshold else 0
        counts.append(value - 1)
        remaining -= abs(value - 1)
        if value == 1:
            counts += [0] * _zero_run(reader)
        while remaining < threshold:
            width -= 1
            threshold >>= 1
    used = (reader.position + BYTE - 1) // BYTE
    if remaining != 1 or len(counts) > symbols or used > len(data):
        raise ZstdError("a broken table description")
    return counts, log, used


class HuffmanTable(NamedTuple):
    """The literal tree: one (symbol, code length) for each value of the next `longest` bits."""

    longest: int
    cells: list[tuple[int, int]]


def _coded_weights(data: bytes) -> list[int]:
    """Weights coded by an FSE table with two states in turns."""
    counts, log, used = read_counts(data, WEIGHT_SYMBOLS, WEIGHT_LOG)
    table = fse_table(counts, log)
    stream = Backward(data[used:])
    states = [stream.take(log), stream.take(log)]
    weights: list[int] = []
    turn = 0
    while len(weights) < MOST_WEIGHTS:
        cell = table.cells[states[turn]]
        weights.append(cell.symbol)
        states[turn] = cell.base + stream.take(cell.bits)
        turn ^= 1
        if stream.position < 0:
            weights.append(table.cells[states[turn]].symbol)
            return weights
    raise ZstdError("too many literal weights")


def _direct_weights(data: bytes, count: int) -> list[int]:
    packed = data[: (count + 1) // 2]
    return [nibble for byte in packed for nibble in (byte >> NIBBLE, byte & NIBBLE_MASK)][:count]


def _tree(weights: list[int]) -> HuffmanTable:
    """The table of the stored weights plus the one implied last weight."""
    total = sum(1 << (weight - 1) for weight in weights if weight)
    longest = total.bit_length()
    left = (1 << longest) - total
    if not total or left & (left - 1) or longest > LONGEST_LITERAL:
        raise ZstdError("literal weights that make no tree")
    full = [*weights, left.bit_length()]
    cells: list[tuple[int, int]] = []
    for weight in range(1, longest + 1):
        for symbol, own in enumerate(full):
            if own == weight:
                cells += [(symbol, longest + 1 - weight)] * (1 << (weight - 1))
    return HuffmanTable(longest, cells)


def read_tree(data: bytes) -> tuple[HuffmanTable, int]:
    """The literal tree at the start of the bytes, and the count of bytes it takes."""
    if not data:
        raise ZstdError("a literal tree is missing")
    head = data[0]
    if head < DIRECT_WEIGHTS:
        return _tree(_coded_weights(data[1 : 1 + head])), 1 + head
    count = head - DIRECT_BASE
    return _tree(_direct_weights(data[1:], count)), 1 + (count + 1) // 2


def huffman_stream(table: HuffmanTable, data: bytes, size: int) -> bytes:
    """`size` literals of one stream, which must end exactly at its first bit."""
    stream = Backward(data)
    out = bytearray(size)
    for index in range(size):
        symbol, bits = table.cells[stream.peek(table.longest)]
        out[index] = symbol
        stream.position -= bits
    if stream.position:
        raise ZstdError("a literal stream does not end where it should")
    return bytes(out)
