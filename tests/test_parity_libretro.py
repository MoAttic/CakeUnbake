"""The libretro driver on a core made of Python functions, so no emulator and no program is needed."""

from __future__ import annotations

import ctypes
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from cakeunbake.parity import libretro
from cakeunbake.parity.contract import ParityError
from cakeunbake.parity.libretro import Machine

RIGHT = 7


class FakeCore:
    """A console whose memory counts its pictures and whose picture shows the button it was given."""

    def __init__(self, pixels: int = libretro.XRGB8888, context: bool = False, loads: bool = True) -> None:
        self.ram = (ctypes.c_uint8 * 8)()
        self.pixels, self.context, self.loads = pixels, context, loads
        self.option = b""
        self.calls: dict[str, Callable[..., int]] = {}
        for name in ("environment", "video_refresh", "audio_sample", "audio_sample_batch", "input_poll", "input_state"):
            setattr(self, f"retro_set_{name}", self._keeper(name))
        for name in ("init", "load_game", "run", "get_system_info", "set_controller_port_device", "serialize"):
            setattr(self, f"retro_{name}", self._method(name))
        self.retro_serialize_size = self._method("size")
        self.retro_get_memory_size = self._method("size")
        self.retro_get_memory_data = self._method("data")
        self.retro_unserialize = self._method("unserialize")

    def _keeper(self, name: str) -> Callable[[Callable[..., int]], None]:
        def keep(callback: Callable[..., int]) -> None:
            self.calls[name] = callback

        return keep

    def _method(self, name: str) -> Callable[..., object]:
        """A plain function, for ctypes callers set `restype` on it."""

        def call(*args: object) -> object:
            method: Callable[..., object] = getattr(self, f"do_{name}")
            return method(*args)

        return call

    def ask(self, command: int, data: object) -> bool:
        return bool(
            self.calls["environment"](command, None if data is None else ctypes.addressof(cast(ctypes.c_int, data)))
        )

    def do_init(self) -> None:
        folder = ctypes.c_char_p()
        assert self.ask(libretro.FOLDERS[0], folder)
        assert folder.value
        flag = ctypes.c_bool(True)
        assert self.ask(libretro.GET_VARIABLE_UPDATE, flag)
        assert not flag.value
        assert not self.ask(99, flag)
        logger = ctypes.c_void_p()
        assert self.ask(libretro.GET_LOG_INTERFACE, logger)
        ctypes.cast(logger, libretro.LOG)(0, b"a core that never asks whether it has a logger")

    def do_load_game(self, game: SimpleNamespace) -> bool:
        assert ctypes.string_at(game._obj[1], game._obj[2]) == b"program"
        assert self.ask(libretro.SET_PIXEL_FORMAT, ctypes.c_int(self.pixels))
        if self.context:
            assert not self.ask(libretro.SET_HW_RENDER, None)
        return self.loads

    def do_set_controller_port_device(self, port: int, device: int) -> None:
        assert (port, device) == (0, libretro.JOYPAD)

    def do_run(self) -> None:
        asked = libretro.Variable(b"renderer", None)
        if self.ask(libretro.GET_VARIABLE, asked):
            self.option = asked[1] or b""
        self.ram[0] += 1
        self.ram[1] = self.calls["input_state"](0, libretro.JOYPAD, 0, RIGHT)
        self.ram[2] = self.calls["input_state"](0, libretro.ANALOG, 0, 1)
        assert self.calls["input_state"](1, libretro.JOYPAD, 0, RIGHT) == 0
        assert self.calls["audio_sample_batch"](None, 5) == 5
        wide = self.pixels == libretro.XRGB8888
        row = bytes((1, 2, 3, 0, 4, 5, 6, 0, 9, 9, 9, 9)) if wide else bytes((0x00, 0xF8, 0xE0, 0x07, 9, 9))
        self.calls["video_refresh"](row * 2, 2, 2, len(row))
        self.calls["video_refresh"](None, 2, 2, len(row))

    def do_get_system_info(self, info: SimpleNamespace) -> None:
        info._obj[0], info._obj[1] = b"Fake", b"1.0"

    def do_size(self, *_: int) -> int:
        return len(self.ram)

    def do_data(self, kind: int) -> int:
        assert kind == libretro.SYSTEM_RAM
        return ctypes.addressof(self.ram)

    def do_serialize(self, buffer: ctypes.Array[ctypes.c_char], _: object) -> bool:
        buffer.raw = bytes(self.ram)
        return True

    def do_unserialize(self, state: bytes, _: object) -> bool:
        self.ram[:] = list(state)
        return self.ram[0] < 9


def machine(
    monkeypatch: pytest.MonkeyPatch, folder: Path, core: FakeCore, option: str = "renderer", value: str = "software"
) -> Machine:
    monkeypatch.setattr(ctypes, "CDLL", lambda path: core)
    program = folder / "program"
    program.write_bytes(b"program")
    return Machine(folder / "core.so", program, {option: value}, folder)


def test_a_run_steps_pictures_with_input_and_shows_the_memory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    core = FakeCore()
    console = machine(monkeypatch, tmp_path, core)
    console.run(3, {RIGHT}, (0, 55))
    assert (core.option, console.version) == (b"software", "Fake 1.0")
    assert bytes(console.memory()[:3]) == bytes((3, 1, 55))
    console.memory()[4] = 77
    assert core.ram[4] == 77
    state = console.save()
    console.run(1)
    assert bytes(console.memory()[:2]) == bytes((4, 0))
    console.restore(state)
    assert console.memory()[0] == 3
    another = machine(monkeypatch, tmp_path, FakeCore(libretro.RGB565), value="other").save()
    for refused in (state[:-8] + bytes((9,) * 8), another, b""):
        with pytest.raises(ParityError, match="refuses the saved state"):
            console.restore(refused)


@pytest.mark.parametrize(
    ("pixels", "row"),
    [(libretro.XRGB8888, (3, 2, 1, 255, 6, 5, 4, 255)), (libretro.RGB565, (255, 0, 0, 255, 0, 255, 0, 255))],
)
def test_a_picture_drops_the_pitch_and_is_opaque(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pixels: int, row: tuple[int, ...]
) -> None:
    console = machine(monkeypatch, tmp_path, FakeCore(pixels))
    with pytest.raises(ParityError, match="drawn nothing"):
        console.picture()
    console.run(1)
    assert (console.picture().width, console.picture().rgba) == (2, bytes(row) * 2)


def test_a_core_that_cannot_be_trusted_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    with pytest.raises(ParityError, match="refuses the program"):
        machine(monkeypatch, tmp_path, FakeCore(loads=False))
    with pytest.raises(ParityError, match="asks for a graphics context"):
        machine(monkeypatch, tmp_path, FakeCore(context=True)).run(1)
    with pytest.raises(ParityError, match="has no option speed"):
        machine(monkeypatch, tmp_path, FakeCore(), "speed").run(1)
