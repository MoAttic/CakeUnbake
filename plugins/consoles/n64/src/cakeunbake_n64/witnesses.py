"""The two witnesses of a cartridge: `n64-archive` reads it by the data files of its decomp, `n64-emulator` runs it.

They share the console's color format and the names of things. They read their pixels, places and times apart: one from
the archives in the image, one from the memory of the running console.
"""

from __future__ import annotations

import json
import math
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import override

from cakeunbake.parity.contract import ParityError, Statement, Value, Witness
from cakeunbake.parity.libretro import Machine
from cakeunbake.parity.program import digest
from cakeunbake.parity.settings import Settings
from cakeunbake_n64.scene import Scene
from cakeunbake_n64.trip import Trip, mean_color

TRAVEL, SECONDS, REST, LEAVES = "lift.travel.", "lift.seconds.", "lift.rest.", "lift.leaves."
TEXTURE, START, LIGHT = "texture.", "start.", "light."
ALONE = "timed, timed"  # ride() refuses a platform that waits for a rider


def _steps(document: object, path: tuple[str, ...]) -> object:
    for step in path:
        if not isinstance(document, dict) or step not in document:
            raise ParityError(f"the catalog has no {step} on the way {' '.join(path)}")
        document = document[step]
    return document


class Archive(Witness):
    """What the decomp knows of a scene, read from its data files and by them from the image."""

    name = "n64-archive"

    def _lifts(self, own: Settings, scene: Scene) -> dict[str, Value]:
        """The platforms of the catalog of the decomp."""
        layout = own.table("lifts")
        catalog = scene.table(layout.text("catalog"))
        levels = _steps(json.loads(catalog.read_text(encoding="utf-8")), (layout.text("list"),))
        key, number = layout.text("key"), layout.whole("number")
        level = [one for one in levels if one.get(key) == number] if isinstance(levels, list) else []
        listed = _steps(level[0], layout.texts("path")) if len(level) == 1 else None
        if not isinstance(listed, list) or len(listed) != len(scene.platforms):
            raise ParityError(f"the catalog does not list the {len(scene.platforms)} platforms of the level {number}")
        rise, slide, angle = (layout.text(name) for name in ("rise", "slide", "angle"))
        time, rests, second = layout.text("time"), layout.texts("rests"), layout.number("a_second")
        facts: dict[str, Value] = {}
        for row in listed:
            lift = row[layout.text("instance")]
            way = (row[slide] * math.sin(row[angle]), row[rise], row[slide] * math.cos(row[angle]))
            facts[f"{TRAVEL}{lift}"] = scene.space.place(way)
            facts[f"{SECONDS}{lift}"] = row[time] / second
            facts[f"{REST}{lift}"] = tuple(row[name] / second for name in rests)
        return facts

    @override
    def testify(self, own: Settings, shared: Settings, inputs: Mapping[str, Path]) -> Statement:
        scene = Scene(shared, inputs)
        facts = self._lifts(own, scene)
        for number, (place, yaw) in enumerate(scene.starts()):
            facts[f"{START}{number}"] = (*scene.space.place(place), abs(yaw))
        for number in scene.textures():
            facts[f"{TEXTURE}{number}"] = scene.picture(number)
        read = {name: digest(scene.table(name)) for name in own.texts("evidence")}
        return Statement({"program": digest(scene.program), **read}, facts)


class Emulator(Witness):
    """What the running program shows of a scene."""

    name = "n64-emulator"

    @override
    def testify(self, own: Settings, shared: Settings, inputs: Mapping[str, Path]) -> Statement:
        scene = Scene(shared, inputs)
        core = inputs[own.text("core")]
        options = own.table("options").named_texts()
        facts: dict[str, Value] = {}
        with tempfile.TemporaryDirectory() as folder:
            machine = Machine(core, scene.program, options, Path(folder))
            trip = Trip(machine, scene, own)
            for platform, one in zip(scene.platforms, trip.rides(), strict=True):
                facts[f"{TRAVEL}{platform.number}"] = scene.space.place(one.travel)
                facts[f"{SECONDS}{platform.number}"] = one.seconds
                facts[f"{REST}{platform.number}"] = one.rest
                facts[f"{LEAVES}{platform.number}"] = ALONE
            memory = trip.memory()
            facts.update({f"{LIGHT}{number}": mean_color(memory, scene.block(number)) for number in scene.scenery()})
            facts.update({f"{TEXTURE}{number}": drawn for number, drawn in trip.pictures().items()})
            evidence = {"program": digest(scene.program), "core": digest(core), "emulator": machine.version, **options}
        return Statement(evidence, facts)


archive = Archive()
emulator = Emulator()
