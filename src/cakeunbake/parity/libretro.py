"""The reference machine: any libretro core, stepped one picture at a time with no window, sound or clock.

A witness gives buttons for a number of pictures, reads the memory of the console and takes the drawn picture. The same
core, options, program and buttons give the same bytes, for nothing here waits or reads the time. A core that asks for a
graphics context is refused: a software renderer draws the same picture on every host.
"""

from __future__ import annotations

import ctypes
import hashlib
from collections.abc import Collection, Mapping
from pathlib import Path

from cakeunbake.parity.contract import CHANNELS, ParityError, Picture

SYSTEM_RAM = 2
JOYPAD, ANALOG = 1, 5
OPAQUE = 255
BYTE, RED_AT, GREEN_AT = 8, 11, 5
FIVE, SIX = 31, 63  # the most a channel of that many bits holds
XRGB8888, RGB565 = 1, 2
GET_CAN_DUPE, SET_HW_RENDER, GET_VARIABLE, GET_VARIABLE_UPDATE = 3, 14, 15, 17
SET_PIXEL_FORMAT, GET_LOG_INTERFACE = 10, 27
FOLDERS = (9, 31)  # the system folder and the save folder

ENVIRONMENT = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_uint, ctypes.c_void_p)
VIDEO = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_size_t)
SAMPLE = ctypes.CFUNCTYPE(None, ctypes.c_int16, ctypes.c_int16)
BATCH = ctypes.CFUNCTYPE(ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t)
POLL = ctypes.CFUNCTYPE(None)
LOG = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p)
STATE = ctypes.CFUNCTYPE(ctypes.c_int16, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint)


# The records of the interface hold pointers and words of the same size, so each is an array.
Variable = ctypes.c_char_p * 2  # key, value
Game = ctypes.c_void_p * 4  # path, data, size, meta
Info = ctypes.c_char_p * 4  # name, version, extensions, then two flags


def rgba_of(raw: bytes, size: tuple[int, int], pitch: int, pixels: int) -> bytes:
    """The rows of a core's picture as opaque RGBA8. `pixels` is its libretro pixel format."""
    width, height = size
    out = bytearray(OPAQUE.to_bytes() * (width * height * CHANNELS))
    stride = width * (CHANNELS if pixels == XRGB8888 else 2)
    rows = b"".join(raw[y * pitch : y * pitch + stride] for y in range(height))
    if pixels == XRGB8888:
        out[0::CHANNELS], out[1::CHANNELS], out[2::CHANNELS] = rows[2::CHANNELS], rows[1::CHANNELS], rows[0::CHANNELS]
        return bytes(out)
    words = [low | high << BYTE for low, high in zip(rows[0::2], rows[1::2], strict=True)]
    out[0::CHANNELS] = bytes((word >> RED_AT) * OPAQUE // FIVE for word in words)
    out[1::CHANNELS] = bytes((word >> GREEN_AT & SIX) * OPAQUE // SIX for word in words)
    out[2::CHANNELS] = bytes((word & FIVE) * OPAQUE // FIVE for word in words)
    return bytes(out)


class Machine:
    """A console with one program in it. `options` are the core options, and one the core never asks for is refused."""

    def __init__(self, core: Path, program: Path, options: Mapping[str, str], folder: Path) -> None:
        self._options = {k.encode(): v.encode() for k, v in options.items()}
        self._asked: set[bytes] = set()
        self._folder = str(folder.resolve()).encode()
        self._buttons: Collection[int] = ()
        self._stick = (0, 0)
        self._pixels = 0
        self._drawn: tuple[bytes, tuple[int, int], int] | None = None
        self._context_asked = False
        self._library = ctypes.CDLL(str(core.resolve()))
        self._library.retro_get_memory_data.restype = ctypes.c_void_p
        self._library.retro_get_memory_size.restype = ctypes.c_size_t
        self._library.retro_load_game.restype = ctypes.c_bool
        self._hold_callbacks()
        self._library.retro_init()
        data = program.read_bytes()
        self._held = (ctypes.create_string_buffer(str(program.resolve()).encode()), ctypes.create_string_buffer(data))
        self._game = Game(*(ctypes.addressof(held) for held in self._held), len(data), None)
        if not self._library.retro_load_game(ctypes.byref(self._game)):
            raise ParityError(f"the core {core.name} refuses the program {program.name}")
        self._library.retro_set_controller_port_device(0, JOYPAD)
        self._identity = hashlib.sha256(repr((self.version, sorted(options.items()))).encode() + data).digest()

    def _hold_callbacks(self) -> None:
        """Hand the core its callbacks and keep them, for it calls them as long as it runs."""
        self._callbacks = {
            "environment": ENVIRONMENT(self._environment),
            "video_refresh": VIDEO(self._video),
            "audio_sample": SAMPLE(lambda left, right: None),
            "audio_sample_batch": BATCH(lambda data, frames: frames),
            "input_poll": POLL(lambda: None),
            "input_state": STATE(self._input),
        }
        self._log = LOG(lambda level, text: None)  # a core may call its logger without asking whether it has one
        for name, callback in self._callbacks.items():
            getattr(self._library, f"retro_set_{name}")(callback)

    def _environment(self, command: int, data: int | None) -> bool:
        self._context_asked |= command == SET_HW_RENDER
        if data is None or command == SET_HW_RENDER:
            return False
        if command == GET_VARIABLE:
            return self._answer_option(data)
        if command == SET_PIXEL_FORMAT:
            self._pixels = ctypes.c_int.from_address(data).value
            return self._pixels in (XRGB8888, RGB565)
        if command in (GET_CAN_DUPE, GET_VARIABLE_UPDATE):
            ctypes.c_bool.from_address(data).value = command == GET_CAN_DUPE
        elif command == GET_LOG_INTERFACE:
            ctypes.c_void_p.from_address(data).value = ctypes.cast(self._log, ctypes.c_void_p).value
        elif command in FOLDERS:
            ctypes.c_char_p.from_address(data).value = self._folder
        else:
            return False
        return True

    def _answer_option(self, data: int) -> bool:
        asked = Variable.from_address(data)
        key = asked[0] or b""
        self._asked.add(key)
        asked[1] = self._options.get(key)
        return key in self._options

    def _video(self, data: int | None, width: int, height: int, pitch: int) -> None:
        if data:  # an empty pointer repeats the picture before
            self._drawn = (ctypes.string_at(data, pitch * height), (width, height), pitch)

    def _input(self, port: int, device: int, index: int, button: int) -> int:
        if port:
            return 0
        if device == JOYPAD:
            return int(button in self._buttons)
        return self._stick[button] if device == ANALOG and index == 0 else 0

    @property
    def version(self) -> str:
        """The name and version of the core, for the evidence."""
        info = Info()
        self._library.retro_get_system_info(ctypes.byref(info))
        return b" ".join(text for text in info[:2] if text).decode()

    def run(self, pictures: int, buttons: Collection[int] = (), stick: tuple[int, int] = (0, 0)) -> None:
        """Step this many pictures with these joypad buttons held and the left stick at this place."""
        self._buttons, self._stick = buttons, stick
        for _ in range(pictures):
            self._library.retro_run()
        if self._context_asked:
            raise ParityError("the core asks for a graphics context: choose its software renderer")
        unknown = sorted(k.decode() for k in self._options.keys() - self._asked)
        if unknown:
            raise ParityError(f"the core has no option {', '.join(unknown)}")

    def memory(self) -> memoryview:
        """The live system memory, in the byte order of the core. Writing to it changes the console."""
        size = self._library.retro_get_memory_size(SYSTEM_RAM)
        at = self._library.retro_get_memory_data(SYSTEM_RAM)
        if not at or not size:
            raise ParityError("the core shows no system memory")
        return memoryview((ctypes.c_uint8 * size).from_address(at)).cast("B")

    def picture(self) -> Picture:
        """The last picture the core drew."""
        if self._drawn is None:
            raise ParityError("the core has drawn nothing")
        raw, size, pitch = self._drawn
        return Picture(*size, rgba_of(raw, size, pitch, self._pixels))

    def save(self) -> bytes:
        """The whole state of the console, behind the digest of its core, its options and its program."""
        size = self._library.retro_serialize_size
        size.restype = ctypes.c_size_t
        buffer = ctypes.create_string_buffer(size())
        self._library.retro_serialize.restype = ctypes.c_bool
        if not self._library.retro_serialize(buffer, ctypes.c_size_t(len(buffer))):
            raise ParityError("the core cannot save its state")
        return self._identity + buffer.raw

    def restore(self, saved: bytes) -> None:
        """Put a saved state back.

        One of another program is refused here, for some cores say yes to it and change nothing.
        """
        self._library.retro_unserialize.restype = ctypes.c_bool
        state = saved.removeprefix(self._identity)
        if state == saved or not self._library.retro_unserialize(state, ctypes.c_size_t(len(state))):
            raise ParityError("the core refuses the saved state")
