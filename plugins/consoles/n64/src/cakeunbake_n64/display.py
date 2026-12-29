"""Read the drawing commands that a program left in memory, and decode the textures they load.

The commands are those of the F3DEX2 microcode and of the RDP, big endian, two words each. A texture counts as seen when
a list loads its indices and its palette and sets its tile. Its pixels come from memory and from nowhere else.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass, field

from cakeunbake.parity.contract import Picture
from cakeunbake_n64.scene import BYTE, color, spread

ADDRESS, OFFSET, SEGMENTS, LIMIT, COMMAND = 0x7FFFFF, 0xFFFFFF, 16, 40000, 8
CALL, END, MOVE_WORD, SET_IMAGE, SET_TILE, TILE_SIZE = 0xDE, 0xDF, 0xDB, 0xFD, 0xF5, 0xF2
SEGMENT_INDEX, WORD = 6, 4
RGBA, INDEXED = 0, 2
WIDE = 2  # the pixel size of 16 bits, which both loads use
INDEX_BITS = {0: 4, 1: 8}
# The fields of a command word: the lowest bit and the width.
CODE, SEGMENT, TILE, MIDDLE, JUMP, LOW = (24, 8), (24, 4), (24, 3), (16, 8), (16, 1), (0, 16)
PIXEL_SIZE, PIXEL_KIND, TILE_WIDTH, TILE_HEIGHT, DIRECT = (19, 2), (21, 3), (14, 10), (2, 10), (28, 4)
TASK = struct.Struct(">16I")
GRAPHICS, TABLES, TABLES_AT, LIST_AT = 1, 0x800, 7, 12  # a task: its kind, the size of its tables, its list


@dataclass(frozen=True)
class Load:
    """One texture as the commands load it: two addresses, a size and the bits of an index."""

    texels: int
    palette: int
    size: tuple[int, int]
    bits: int


@dataclass
class _State:
    segments: list[int] = field(default_factory=lambda: [0] * SEGMENTS)
    texels: int = 0
    palette: int = 0
    bits: int = 0
    size: tuple[int, int] = (0, 0)
    left: int = LIMIT


def _bits(word: int, field: tuple[int, int]) -> int:
    at, width = field
    return word >> at & (1 << width) - 1


def lists(memory: bytes) -> list[int]:
    """The addresses of the display lists of the graphics tasks that lie in memory."""
    found = set()
    key = struct.pack(">I", TABLES)
    at = memory.find(key)
    while at >= 0:
        start = at - TABLES_AT * WORD
        if start >= 0 and start % WORD == 0 and start + TASK.size <= len(memory):
            record = TASK.unpack_from(memory, start)
            if record[0] == GRAPHICS and record[LIST_AT] & ADDRESS and record[LIST_AT + 1]:
                found.add(record[LIST_AT] & ADDRESS)
        at = memory.find(key, at + 1)
    return sorted(found)


def _image(first: int, address: int, state: _State) -> Iterator[Load]:
    """An image is the indices or, after them, the palette that ends the load."""
    if _bits(first, PIXEL_SIZE) != WIDE:
        return
    kind = _bits(first, PIXEL_KIND)
    if kind == INDEXED:
        state.texels, state.palette = address, 0
    elif kind == RGBA:
        state.palette = address
    if state.texels and state.palette and state.bits:
        yield Load(state.texels, state.palette, state.size, state.bits)


def _tile(code: int, first: int, second: int, state: _State) -> None:
    """What the drawing tile, number 0, holds. The other tiles only carry a load."""
    if _bits(second, TILE):
        return
    if code == SET_TILE:
        state.bits = INDEX_BITS.get(_bits(first, PIXEL_SIZE), 0) if _bits(first, PIXEL_KIND) == INDEXED else 0
    else:
        state.size = (_bits(second, TILE_WIDTH) + 1, _bits(second, TILE_HEIGHT) + 1)


def _walk(memory: bytes, at: int, state: _State) -> Iterator[Load]:
    while state.left and at + COMMAND <= len(memory):
        state.left -= 1
        first, second = struct.unpack_from(">II", memory, at)
        at += COMMAND
        code = _bits(first, CODE)
        base = 0 if _bits(second, DIRECT) else state.segments[_bits(second, SEGMENT)]
        address = base + (second & OFFSET) & ADDRESS
        if code == END:
            return
        if code == CALL:
            yield from _walk(memory, address, state)
            if _bits(first, JUMP):  # a jump, which does not come back
                return
        elif code == MOVE_WORD and _bits(first, MIDDLE) == SEGMENT_INDEX:
            state.segments[_bits(first, LOW) // WORD % SEGMENTS] = second & ADDRESS
        elif code == SET_IMAGE:
            yield from _image(first, address, state)
        elif code in (SET_TILE, TILE_SIZE):
            _tile(code, first, second, state)


def loads(memory: bytes) -> list[Load]:
    """Every indexed texture that the lists in memory load, in the order of its addresses."""
    found = {load for at in lists(memory) for load in _walk(memory, at, _State())}
    return sorted(found, key=lambda load: (load.texels, load.palette, load.size))


def texels_of(memory: bytes, load: Load) -> bytes:
    """The palette indices that the program loaded."""
    width, height = load.size
    return memory[load.texels : load.texels + width * height * load.bits // BYTE]


def picture(memory: bytes, load: Load) -> Picture:
    """The pixels that the loaded indices and the loaded palette give."""
    stored = memory[load.palette : load.palette + (2 << load.bits)]
    colors = [color(word) for (word,) in struct.iter_unpack(">H", stored)]
    return Picture(*load.size, b"".join(colors[value] for value in spread(texels_of(memory, load), load.bits)))
