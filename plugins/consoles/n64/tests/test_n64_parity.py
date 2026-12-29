"""The two witnesses of a cartridge on a level, a decomp and a console made in memory."""

from __future__ import annotations

import json
import struct
from collections.abc import Collection
from pathlib import Path

import pytest

from cakeunbake.parity.contract import ParityError, Picture
from cakeunbake.parity.settings import Settings
from cakeunbake_n64 import archive, display, trip, witnesses
from cakeunbake_n64.ride import ride
from cakeunbake_n64.scene import Block, Scene, Vec, color
from cakeunbake_n64.trip import Steps, Trip

RED, CLEAR = 0xF801, 0x07C0  # RGBA5551
LIFT, WALL, TEXTURE = 5, 6, 7
REST: Vec = (100.0, 20.0, 300.0)
DOOR: Vec = (90.0, 20.0, 310.0)


def indexed(*parts: bytes) -> bytes:
    ends = [4 * (len(parts) + 2)]
    for part in parts:
        ends.append(ends[-1] + len(part))
    return struct.pack(f">{len(ends) + 1}I", len(parts), *ends) + b"".join(parts)


def planes(stride: int, *rows: bytes) -> bytes:
    return struct.pack(">II", stride, len(rows)) + b"".join(bytes(row[k] for row in rows) for k in range(stride))


def corner(x: int) -> bytes:
    return struct.pack(">3hH2h4B", x, 0, 0, 0, 0, 0, 0, 127, 0, 255)


def model(texture: int) -> bytes:
    batch = indexed(struct.pack(">6I", texture, 0, 0, 0, 0, 0), b"")
    return indexed(b"", indexed(indexed(planes(16, corner(1), corner(2))), b"", indexed(indexed(batch))))


TEXELS = bytes((0x01,)) * 128
PALETTE = struct.pack(">2H", CLEAR, RED) + bytes(28)
SHARED = {
    "program": "rom",
    "tables": "decomp",
    "space": {"metres": 0.5, "axes": [1, 1, -1]},
    "level": {
        "spans": "levels.tsv",
        "number": 3,
        "movers": [LIFT],
        "cells": [1],
        "placed": {"path": [0], "stride": 16, "place": 4, "object": 2},
        "scenery": [{"table": 0, "stride": 4, "object": 2}],
    },
    "objects": {"spans": "objects.tsv", "vertices": [1, 0, 0], "batches": [1, 2, 0]},
    "pictures": {
        "spans": "textures.tsv",
        "format": 0,
        "width": 2,
        "height": 3,
        "bits": {"1": 4},
        "sets": 2,
        "picture": 1,
    },
    "starts": {"spans": "levels.tsv", "number": 4, "scene": 9, "stride": 16},
}


@pytest.fixture
def scene(tmp_path: Path) -> Scene:
    placed = struct.pack(">HH3f", 0, LIFT, *REST)
    level = indexed(planes(16, placed), indexed(bytes(8), indexed(planes(4, struct.pack(">HH", 0, WALL)))))
    starts = indexed(struct.pack(">II2i", 4, 2, 8, 9), struct.pack(">II8f", 16, 2, 0, 0, 0, 0, *DOOR, -1.5))
    head = bytes((1, 0, 4, 4))
    picture = indexed(head, indexed(bytes(128), TEXELS), indexed(bytes(32), PALETTE))
    image, tables = b"", {"levels": {3: level, 4: starts}, "objects": {LIFT: model(TEXTURE), WALL: model(0xFFFFFFFF)}}
    for name, entries in {**tables, "textures": {TEXTURE: picture}}.items():
        lines = ["index\tstart\tend"]
        for number, data in entries.items():
            lines.append(f"{number}\t{len(image):#x}\t{len(image) + len(data):#x}")
            image += data
        (tmp_path / f"{name}.tsv").write_text("\n".join(lines) + "\n")
    (tmp_path / "rom").write_bytes(image)
    return Scene(Settings(SHARED, "shared"), {"rom": tmp_path / "rom", "decomp": tmp_path})


def test_a_scene_is_read_by_the_tables_of_the_decomp(scene: Scene) -> None:
    assert [(one.number, one.object, one.place) for one in scene.platforms] == [(0, LIFT, REST)]
    assert (scene.scenery(), scene.textures(), scene.starts()) == ((WALL,), (TEXTURE,), ((DOOR, -1.5),))
    assert scene.block(WALL) == Block(WALL, (corner(1), corner(2)))
    drawn = scene.picture(TEXTURE)
    assert (drawn.width, drawn.height, drawn.rgba[:8]) == (16, 16, color(CLEAR) + color(RED))
    assert scene.space.place(REST) == (50.0, 10.0, -150.0)


def test_bytes_that_are_no_archive_are_refused(tmp_path: Path) -> None:
    for data, message in (
        (b"1234", "no indexed set"),
        (struct.pack(">II", 99, 8), "does not fit"),
        (struct.pack(">4I", 1, 99, 12, 0), "do not rise"),
    ):
        with pytest.raises(ParityError, match=message):
            archive.members(data)
    with pytest.raises(ParityError, match="has no member 3"):
        archive.inside(indexed(b"a"), (3,))
    with pytest.raises(ParityError, match="is not one of the stride 8"):
        archive.rows(planes(4, b"abcd"), 8)
    (tmp_path / "t.tsv").write_text("index\tstart\tend\n1\t0x0\t0x1\n")
    with pytest.raises(ParityError, match=r"t\.tsv has no entry 2"):
        archive.span(tmp_path / "t.tsv", 2)


def catalog(**changed: object) -> dict[str, object]:
    row = {"n": 0, "up": 8.0, "out": 4.0, "way": 0.0, "time": 45.0, "go": 15.0, "back": 0.0}
    return {"levels": [{"level": 3, "lifts": [{**row, **changed}]}, {"level": 5, "lifts": []}]}


LIFTS = {
    "catalog": "catalog.json",
    "list": "levels",
    "key": "level",
    "number": 3,
    "path": ["lifts"],
    "instance": "n",
    "rise": "up",
    "slide": "out",
    "angle": "way",
    "time": "time",
    "rests": ["go", "back"],
    "a_second": 15,
}


def test_the_archive_witness_tells_lifts_starts_and_textures(scene: Scene, tmp_path: Path) -> None:
    (tmp_path / "catalog.json").write_text(json.dumps(catalog()))
    inputs = {"rom": tmp_path / "rom", "decomp": tmp_path}
    own = {"evidence": ["catalog.json"], "lifts": LIFTS}
    said = witnesses.archive.testify(Settings(own, "own"), Settings(SHARED, "shared"), inputs)
    assert said.facts["lift.travel.0"] == (0.0, 4.0, -2.0)
    assert (said.facts["lift.seconds.0"], said.facts["lift.rest.0"]) == (3.0, (1.0, 0.0))
    assert said.facts["start.0"] == (45.0, 10.0, -155.0, 1.5)
    assert said.facts[f"texture.{TEXTURE}"] == scene.picture(TEXTURE)
    assert set(said.evidence) == {"program", "catalog.json"}
    another = Settings({**own, "lifts": {**LIFTS, "number": 5}}, "own")
    with pytest.raises(ParityError, match="does not list the 1 platforms of the level 5"):
        witnesses.archive.testify(another, Settings(SHARED, "shared"), inputs)


def height(picture: int, rest: int = 48, way: int = 150, frame: int = 3) -> float:
    """A platform that rests, takes `way` pictures up by 90 and turns at once."""
    at = picture // frame * frame % (rest + 2 * way)
    up = max(0, at - rest)
    return 90.0 * (up if up <= way else 2 * way - up) / way


def test_a_ride_gives_the_way_the_time_and_both_rests() -> None:
    found = ride((0.0, 0.0, 0.0), [(0.0, height(k), 0.0) for k in range(1000)], 50)
    assert found.travel == (0.0, 90.0, 0.0)
    assert found.seconds == pytest.approx(3.0, abs=0.07)
    assert found.rest == pytest.approx((0.96, 0.0), abs=0.07)


def test_a_platform_that_sleeps_or_is_seen_too_briefly_is_refused() -> None:
    with pytest.raises(ParityError, match="does not move"):
        ride(REST, [REST] * 50, 50)
    with pytest.raises(ParityError, match="whole round"):
        ride((0.0, 0.0, 0.0), [(0.0, height(k), 0.0) for k in range(120)], 50)


def test_steps_are_buttons_and_counts() -> None:
    assert Steps.read("A+UP*2 1").singles() == [frozenset({0, 4}), frozenset({0, 4}), frozenset()]
    for slip in ("JUMP*2", "START*", "x"):
        with pytest.raises(ParityError, match="is no step"):
            Steps.read(slip)


INDICES, COLORS, LIST, PART, TASK = 0x100, 0x200, 0x300, 0x400, 0x500


def drawing(memory: bytearray, palette: bytes = PALETTE) -> None:
    """One texture that a list loads through a segment and a call."""
    memory[INDICES : INDICES + len(TEXELS)] = TEXELS
    memory[COLORS : COLORS + len(palette)] = palette
    struct.pack_into(">6I", memory, LIST, 0xDB060008, 0x80000000 | INDICES, 0xDE000000, PART, 0xDF000000, 0)
    load = (0xFD500000, 0x02000000, 0xF5500000, 0x07000000, 0xF5400000, 0, 0xF2000000, 0x0003C03C)
    struct.pack_into(">12I", memory, PART, *load, 0xFD100000, 0x80000000 | COLORS, 0xDF000000, 0)
    task = (1, 0, 0, 0, 0, 0, 0, 0x800, 0, 0, 0, 0, 0x80000000 | LIST, 24, 0, 0)
    struct.pack_into(">16I", memory, TASK, *task)


def test_a_texture_is_decoded_from_what_the_commands_load() -> None:
    memory, other = bytearray(0x600), bytearray(0x600)
    drawing(memory)
    drawing(other, bytes(4))
    (load,) = display.loads(bytes(memory))
    assert load == display.Load(INDICES, COLORS, (16, 16), 4)
    assert display.picture(bytes(memory), load).rgba[:8] == color(CLEAR) + color(RED)
    assert display.picture(bytes(other), load) != display.picture(bytes(memory), load)
    assert display.lists(bytes(64) + struct.pack(">I", 0x800) + bytes(64)) == []


def test_only_a_copy_with_colors_counts_as_lit() -> None:
    block = Block(WALL, (corner(1), corner(1), corner(2)))
    reds = (0, 100, 200)
    lit = b"".join(row[:12] + bytes((red, 0, 0, 255)) for row, red in zip(block.rows, reds, strict=True))
    assert trip.mean_color(b"".join(block.rows) + lit, block) == (125.0, 0.0, 0.0)
    with pytest.raises(ParityError, match="no lit copy of the object 6"):
        trip.mean_color(b"".join(block.rows), block)


class FakeConsole:
    """A program with one platform that sleeps while the player is far, in memory kept in the order of the host."""

    RECORD, PLAYER = 0x1000, 0x2000

    def __init__(self, wakes: bool = True) -> None:
        self.ram, self.time, self.wakes = bytearray(0x3000), 0, wakes

    def _put(self, at: int, place: Vec) -> None:
        struct.pack_into("<3f", self.ram, at, *place)

    def memory(self) -> memoryview:
        return memoryview(self.ram)

    def run(self, pictures: int, buttons: Collection[int] = ()) -> None:
        for _ in range(pictures):
            self.time += 1
            if self.time == 5:
                struct.pack_into("<I", self.ram, self.RECORD - 4, 0x01000000 | LIFT)
                self._put(self.PLAYER, DOOR)
                shown = bytearray(0x600)
                drawing(shown)
                self.ram[:0x600] = trip.big_endian(bytes(shown))
            if self.time >= 5:
                near = struct.unpack_from("<3f", self.ram, self.PLAYER) == DOOR and self.wakes and self.time > 20
                place = (REST[0], REST[1] + (height(self.time) if near else 0), REST[2])
                self._put(self.RECORD, place)
                self._put(self.RECORD + 0x84, place)

    def save(self) -> bytes:
        return struct.pack("<I", self.time) + bytes(self.ram)

    def restore(self, saved: bytes) -> None:
        self.time, self.ram[:] = struct.unpack_from("<I", saved)[0], saved[4:]


OWN = {
    "pictures_a_second": 50,
    "enter": "START*1 1",
    "load": "START*2 10",
    "movers": {"place_again": 0x84, "watch": 900},
    "player": {"above": 0x2000, "reach": 100, "settle": 2},
}


def test_a_trip_times_the_platform_and_sees_the_texture(scene: Scene) -> None:
    visit = Trip(FakeConsole(), scene, Settings(OWN, "own"))  # type: ignore[arg-type]
    (found,) = visit.rides()
    assert found.travel == (0.0, 90.0, 0.0)
    assert found.seconds == pytest.approx(3.0, abs=0.07)
    assert visit.pictures() == {TEXTURE: scene.picture(TEXTURE)}
    assert isinstance(visit.pictures()[TEXTURE], Picture)


def test_a_platform_that_waits_for_a_rider_stops_the_trip(scene: Scene) -> None:
    visit = Trip(FakeConsole(wakes=False), scene, Settings(OWN, "own"))  # type: ignore[arg-type]
    with pytest.raises(ParityError, match="does not move while nobody rides it"):
        visit.rides()
