"""One level of a cartridge by the data files of its decomp: what stands in it, what moves and what it draws.

The case file says which table names which bytes and where a row holds what. Nothing here knows a game.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from cakeunbake.parity.contract import ParityError, Picture
from cakeunbake.parity.settings import Settings
from cakeunbake_n64.archive import HEAD, inside, members, rows, span

VERTEX = 16  # bytes: x, y, z, a flag, s, t, then the normal or the color
NO_TEXTURE = 0xFFFFFFFF
ALPHA, LAST = 255, 31
RED, GREEN = 11, 6  # where the channels of a color begin, five bits each
FILL, SPARE = 3, 2  # five bits become eight by their own top bits
BYTE, NIBBLE, LOW_HALF, WORD = 8, 4, 15, 4
STRIDE = "stride"

Vec = tuple[float, float, float]


def color(word: int) -> bytes:
    """A 16 bit color of the console as RGBA8."""
    parts = (word >> RED, word >> GREEN & LAST, word >> 1 & LAST)
    return bytes((*(v << FILL | v >> SPARE for v in parts), ALPHA * (word & 1)))


def spread(values: bytes, bits: int) -> bytes:
    """One byte for each palette index. Two indices of four bits share a byte, the upper one first."""
    if bits == BYTE:
        return values
    return bytes(half for value in values for half in (value >> NIBBLE, value & LOW_HALF))


@dataclass(frozen=True)
class Space:
    """How a place of the cartridge becomes one of the port: metres of a unit, and 1 or -1 for each axis."""

    metres: float
    axes: tuple[float, ...]

    def place(self, at: Vec) -> Vec:
        """A place or a way of the cartridge in metres of the port."""
        x, y, z = (value * self.metres * axis for value, axis in zip(at, self.axes, strict=True))
        return (x, y, z)


@dataclass(frozen=True)
class Block:
    """The stored vertices of an object."""

    object: int
    rows: tuple[bytes, ...]


@dataclass(frozen=True)
class Placed:
    """An object with its number in the level and its place."""

    number: int
    object: int
    place: Vec


class Scene:
    """The level that the shared table of a case names."""

    def __init__(self, shared: Settings, inputs: Mapping[str, Path]) -> None:
        self._shared = shared
        self._tables = inputs[shared.text("tables")]
        self.program = inputs[shared.text("program")]
        self._image = self.program.read_bytes()
        space = shared.table("space")
        self.space = Space(space.number("metres"), space.numbers("axes"))
        self.placed = self._placed()
        movers = shared.table("level").wholes("movers")
        self.platforms = tuple(one for one in self.placed if one.object in movers)
        if not self.platforms:
            raise ParityError("the level places none of its movers")

    def table(self, name: str) -> Path:
        """A data file of the decomp."""
        path = self._tables / name
        if not path.is_file():
            raise ParityError(f"the decomp has no {name}")
        return path

    def _cut(self, spans: Settings, number: int) -> bytes:
        start, end = span(self.table(spans.text("spans")), number)
        return self._image[start:end]

    def _level(self) -> tuple[Settings, bytes]:
        level = self._shared.table("level")
        return level, self._cut(level, level.whole("number"))

    def _placed(self) -> tuple[Placed, ...]:
        level, data = self._level()
        layout = level.table("placed")
        place, named = layout.whole("place"), layout.whole("object")
        found = rows(inside(data, layout.wholes("path")), layout.whole(STRIDE))
        return tuple(
            Placed(n, struct.unpack_from(">H", row, named)[0], struct.unpack_from(">3f", row, place))
            for n, row in enumerate(found)
        )

    def scenery(self) -> tuple[int, ...]:
        """The numbers of the objects that stand still."""
        level, data = self._level()
        found: set[int] = set()
        cells = members(inside(data, level.wholes("cells")))
        for layout in level.tables("scenery"):
            table, stride, named = layout.whole("table"), layout.whole(STRIDE), layout.whole("object")
            for cell in cells:
                parts = members(cell) if len(cell) > HEAD else []
                here = rows(parts[table], stride) if parts else []
                found.update(struct.unpack_from(">H", row, named)[0] for row in here)
        return tuple(sorted(found))

    def block(self, number: int) -> Block:
        """The vertices of an object."""
        objects = self._shared.table("objects")
        return Block(number, tuple(rows(inside(self._cut(objects, number), objects.wholes("vertices")), VERTEX)))

    def textures(self) -> tuple[int, ...]:
        """The numbers of the textures that the objects of the level name."""
        objects = self._shared.table("objects")
        found: set[int] = set()
        for number in {*self.scenery(), *(one.object for one in self.platforms)}:
            for batch in members(inside(self._cut(objects, number), objects.wholes("batches"))):
                found.add(struct.unpack_from(">I", inside(batch, (0,)))[0])
        return tuple(sorted(found - {NO_TEXTURE}))

    def _texture(self, number: int) -> tuple[tuple[int, int, int], list[bytes], list[bytes]]:
        layout = self._shared.table("pictures")
        data = self._cut(layout, number)
        head = inside(data, (0,))
        kinds = layout.table("bits").named_wholes()
        kind = str(head[layout.whole("format")])
        if kind not in kinds:
            raise ParityError(f"the texture {number} has the format {kind}, which the case does not name")
        width, height = 1 << head[layout.whole("width")], 1 << head[layout.whole("height")]
        size = width * height * kinds[kind] // BYTE
        frames = [frame[:size] for frame in members(inside(data, (1,)))]
        return (width, height, kinds[kind]), frames, members(inside(data, (2,)))

    def texels(self, number: int) -> set[bytes]:
        """The palette indices of every picture of a texture."""
        return set(self._texture(number)[1])

    def picture(self, number: int) -> Picture:
        """The picture that a texture shows in this scene. One with a picture for each set shows that of the scene."""
        layout = self._shared.table("pictures")
        (width, height, bits), frames, palettes = self._texture(number)
        shown = layout.whole("picture") if len(frames) == layout.whole("sets") else 0
        stored = palettes[shown if len(palettes) == len(frames) else 0]
        colors = [color(word) for (word,) in struct.iter_unpack(">H", stored)]
        return Picture(width, height, b"".join(colors[value] for value in spread(frames[shown], bits)))

    def starts(self) -> tuple[tuple[Vec, float], ...]:
        """The places where a player enters this level, each with its yaw."""
        layout = self._shared.table("starts")
        keys, points = members(self._cut(layout, layout.whole("number")))
        count, stride, wanted = struct.unpack_from(">I", keys, WORD)[0], layout.whole(STRIDE), layout.whole("scene")
        found = []
        for i, key in enumerate(struct.unpack_from(f">{count}i", keys, HEAD)):
            if key == wanted:
                x, y, z, yaw = struct.unpack_from(">4f", points, HEAD + i * stride)
                found.append(((x, y, z), yaw))
        if not found:
            raise ParityError(f"no start has the scene {wanted}")
        return tuple(found)
