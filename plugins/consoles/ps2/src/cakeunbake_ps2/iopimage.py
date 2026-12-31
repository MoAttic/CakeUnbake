"""An IOP image such as `IOP.IMG`: a ROM directory and the files it lists, each on a 16 byte step."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from cakeunbake.plugin import PluginError

ROW = struct.Struct("<10sHI")
"""One directory row: the name, the size of its extra information and the size of its file."""
ALIGNMENT = 16
FIRST_NAMES = ("RESET", "ROMDIR")
MAGIC = b"RESET\0\0\0\0\0"
"""The first bytes of an image: the name of its first row."""


@dataclass(frozen=True)
class Entry:
    """One file of an image: its name and the span of its bytes."""

    name: str
    offset: int
    size: int


def is_image(head: bytes) -> bool:
    """True when the bytes start as an IOP image does."""
    return head.startswith(MAGIC)


def _rows(label: str, image: bytes) -> list[tuple[str, int]]:
    """The name and size of every directory row up to the empty row that ends the directory."""
    rows: list[tuple[str, int]] = []
    for at in range(0, len(image) - ROW.size + 1, ROW.size):
        raw = image[at : at + ROW.size]
        if raw == bytes(ROW.size):
            return rows
        name, _extra, size = ROW.unpack(raw)
        rows.append((name.split(b"\0")[0].decode("latin-1"), size))
    raise PluginError(f"{label}: the directory has no empty row at its end")


def parse(label: str, image: bytes) -> list[Entry]:
    """Every file of an image in directory order, refused unless each one stands inside the image."""
    rows = _rows(label, image)
    if tuple(name for name, _size in rows[: len(FIRST_NAMES)]) != FIRST_NAMES:
        raise PluginError(f"{label} is no IOP image: its directory does not start with RESET and ROMDIR")
    directory = (len(rows) + 1) * ROW.size
    if rows[0][1] != 0 or rows[1][1] != directory:
        raise PluginError(f"{label}: RESET and ROMDIR do not give a directory of {directory} bytes")
    entries: list[Entry] = []
    at = 0
    for name, size in rows:
        if at + size > len(image):
            raise PluginError(f"{label}: {name} runs past the end of the image")
        entries.append(Entry(name, at, size))
        at += -(-size // ALIGNMENT) * ALIGNMENT
    return entries
