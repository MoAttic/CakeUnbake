"""Drive a program in the emulator into a scene and measure it there.

The names of things come from the scene, so that a texture and an object are called what the decomp calls them. Every
value is measured in the running console.
"""

from __future__ import annotations

import math
import struct
from array import array
from collections.abc import Sequence
from dataclasses import dataclass

from cakeunbake.parity.contract import ParityError, Picture
from cakeunbake.parity.libretro import Machine
from cakeunbake.parity.settings import Settings
from cakeunbake_n64 import display
from cakeunbake_n64.ride import Ride, ride
from cakeunbake_n64.scene import VERTEX, Block, Scene, Vec

BUTTONS = {"A": 0, "B": 1, "START": 3, "UP": 4, "DOWN": 5, "LEFT": 6, "RIGHT": 7, "L": 10, "R": 11, "Z": 12}
PLACE = struct.Struct("<3f")  # the core keeps each word of the console in the order of the host
FLOAT, HALF = 4, 2
CORNER = 6  # bytes of the place of a vertex
COLOR, CHANNELS = slice(12, 15), 3
BESIDE = 3.0  # units that a player may stand off his start


@dataclass(frozen=True)
class Steps:
    """What to hold for how many pictures. The text `START*6 60` holds START for 6 pictures and then nothing for 60."""

    held: tuple[tuple[frozenset[int], int], ...]

    @staticmethod
    def read(text: str) -> Steps:
        """The steps of a text."""
        out = []
        for word in text.split():
            names, star, count = word.rpartition("*")
            unknown = [name for name in names.split("+") if name not in BUTTONS] if star else []
            if unknown or not count.isdigit():
                raise ParityError(f"{word} is no step: write a count, or a button, * and a count")
            out.append((frozenset(BUTTONS[name] for name in names.split("+")) if star else frozenset(), int(count)))
        return Steps(tuple(out))

    def singles(self) -> list[frozenset[int]]:
        """The buttons of each picture."""
        return [buttons for buttons, count in self.held for _ in range(count)]


def big_endian(memory: bytes) -> bytes:
    """The memory in the byte order of the console."""
    words = array("I", memory)
    words.byteswap()
    return words.tobytes()


def find_all(memory: bytes, key: bytes) -> list[int]:
    """Every place of a key, also inside another one."""
    out = []
    at = memory.find(key)
    while at >= 0:
        out.append(at)
        at = memory.find(key, at + 1)
    return out


def platform_records(memory: bytes, objects: Sequence[int], again: int) -> list[int]:
    """The addresses of the places of moving objects, in the order of memory.

    A record holds the number of its object in the low half of a word, then the place, and the same place `again` bytes
    later.
    """
    found = []
    for number in sorted(set(objects)):
        for at in find_all(memory, struct.pack(">H", number)):
            start = at + HALF
            place = memory[start : start + PLACE.size]
            if start % FLOAT == 0 and any(place) and place == memory[start + again : start + again + PLACE.size]:
                found.append(start)
    return sorted(found)


def lit_copies(memory: bytes, block: Block) -> list[list[bytes]]:
    """The copies of the vertices of an object that the program drew colors into."""
    places = [row[:CORNER] for row in block.rows]
    stored = [row[COLOR] for row in block.rows]
    found = []
    for at in find_all(memory, places[0]):
        rows = [memory[at + VERTEX * k : at + VERTEX * (k + 1)] for k in range(len(places))]
        if [row[:CORNER] for row in rows] == places and [row[COLOR] for row in rows] != stored:
            found.append(rows)
    return found


def mean_color(memory: bytes, block: Block) -> Vec:
    """The mean color of an object over its corners. Vertices at one place of one copy count as one."""
    corners: dict[tuple[int, bytes], list[bytes]] = {}
    for number, rows in enumerate(lit_copies(memory, block)):
        for row in rows:
            corners.setdefault((number, row[:CORNER]), []).append(row[COLOR])
    if not corners:
        raise ParityError(f"the memory holds no lit copy of the object {block.object}")
    means = [[sum(c[k] for c in colors) / len(colors) for k in range(CHANNELS)] for colors in corners.values()]
    red, green, blue = (sum(mean[k] for mean in means) / len(means) for k in range(CHANNELS))
    return (red, green, blue)


class Trip:
    """One trip of the program into the scene."""

    def __init__(self, machine: Machine, scene: Scene, own: Settings) -> None:
        self._machine, self._scene = machine, scene
        self.rate = own.whole("pictures_a_second")
        self._enter = Steps.read(own.text("enter"))
        self._load = Steps.read(own.text("load"))
        movers = own.table("movers")
        self._again, self._watch = movers.whole("place_again"), movers.whole("watch")
        player = own.table("player")
        self._above, self._reach = player.whole("above"), player.number("reach")
        self._settle = player.whole("settle")
        self._starts = [place for place, _ in scene.starts()]
        self._player: list[int] = []

    def _play(self, steps: Steps) -> None:
        for buttons, count in steps.held:
            self._machine.run(count, buttons)

    def memory(self) -> bytes:
        """The memory of the console now."""
        return big_endian(bytes(self._machine.memory()))

    def _at(self, address: int) -> Vec:
        x, y, z = PLACE.unpack_from(self._machine.memory(), address)
        return (x, y, z)

    def rides(self) -> list[Ride]:
        """Enter the scene twice: once to learn where the platforms lie, once to see each at rest in its first picture.

        A program may let a platform far from the player sleep, so each is watched from the start next to it. Nobody
        stands on it.
        """
        self._play(self._enter)
        menu = self._machine.save()
        self._play(self._load)
        platforms = self._scene.platforms
        records = platform_records(self.memory(), [one.object for one in platforms], self._again)
        if len(records) != len(platforms):
            raise ParityError(f"the memory holds {len(records)} platforms and the level {len(platforms)}")
        self._machine.restore(menu)
        rest = self._rest(records)
        beside: dict[Vec, list[int]] = {}
        for at in records:
            beside.setdefault(min(self._starts, key=lambda start: math.dist(start, rest[at])), []).append(at)
        found: dict[int, Ride] = {}
        for start, near in sorted(beside.items()):
            self.stand(start)
            for at, places in self._places(near).items():
                found[at] = ride(rest[at], places, self.rate)
        return [found[at] for at in records]

    def _rest(self, records: Sequence[int]) -> dict[int, Vec]:
        """The first place of each platform while the scene loads. The level says which first place is its own."""
        first: dict[int, Vec] = {}
        wanted = dict(zip(records, self._scene.platforms, strict=True))
        for buttons in self._load.singles():
            self._machine.run(1, buttons)
            for at, platform in wanted.items():
                if at not in first and math.dist(self._at(at), platform.place) < 1:
                    first[at] = self._at(at)
        if len(first) != len(records):
            raise ParityError("a platform does not begin at its place in the level")
        return first

    def _places(self, records: Sequence[int]) -> dict[int, list[Vec]]:
        seen: dict[int, list[Vec]] = {at: [] for at in records}
        for _ in range(self._watch):
            self._machine.run(1)
            for at, places in seen.items():
                places.append(self._at(at))
        return seen

    def pictures(self) -> dict[int, Picture]:
        """Move the player over the level until the program drew each texture of it."""
        names: dict[bytes, list[int]] = {}
        wanted = self._scene.textures()
        for number in wanted:
            for texels in self._scene.texels(number):
                names.setdefault(texels, []).append(number)
        seen: dict[int, Picture] = {}
        for place in (None, *self._starts, *(one.place for one in self._scene.placed)):
            if place:
                self.stand(place)
            self._look(names, seen)
            if len(seen) == len(wanted):
                break
        return seen

    def _look(self, names: dict[bytes, list[int]], seen: dict[int, Picture]) -> None:
        """Add the textures of the last pictures to those seen."""
        memory = self.memory()
        for load in display.loads(memory):
            for number in names.get(display.texels_of(memory, load), ()):
                drawn = display.picture(memory, load)
                if seen.setdefault(number, drawn) != drawn:
                    raise ParityError(f"the program draws the texture {number} in two ways")

    def stand(self, place: Vec) -> None:
        """Put the player at a place by moving every copy of his own."""
        self._player = self._player or self._find_player()
        live = self._machine.memory()
        old = [self._at(at) for at in self._player]
        feet = min(y for _, y, _ in old)
        for at, (_, y, _) in zip(self._player, old, strict=True):
            PLACE.pack_into(live, at, place[0], place[1] + y - feet, place[2])
        self._machine.run(self._settle)

    def _find_player(self) -> list[int]:
        """The addresses that hold the place of the player: the start with the most copies is where he entered."""
        floats = array("f", bytes(self._machine.memory()))
        best: list[int] = []
        for x, y, z in self._starts:
            near = [k for k in range(self._above // FLOAT, len(floats) - 2) if abs(floats[k] - x) < BESIDE]
            hits = [
                FLOAT * k
                for k in near
                if abs(floats[k + 2] - z) < BESIDE and -BESIDE <= floats[k + 1] - y < self._reach
            ]
            best = max(best, hits, key=len)
        if not best:
            raise ParityError("the memory holds no player at a start of the level")
        return best
