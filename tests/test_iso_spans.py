from __future__ import annotations

import struct
from collections.abc import Callable

import pytest

from cakeunbake.binary.iso9660 import Iso9660, IsoError, Span
from cakeunbake.binary.sector import write_image

SIZE = 2048
FILE_A = b"a" * 3000
FILE_B = b"b" * SIZE


def record(name: bytes, lba: int, size: int, flags: int = 0) -> bytes:
    out = bytearray(33 + len(name) + (1 - len(name) % 2))
    out[0] = len(out)
    struct.pack_into("<I", out, 2, lba)
    struct.pack_into("<I", out, 10, size)
    out[25] = flags
    out[32] = len(name)
    out[33 : 33 + len(name)] = name
    return bytes(out)


def dots(lba: int) -> bytes:
    return record(b"\0", lba, SIZE, 2) + record(b"\1", 20, SIZE, 2)


def volume(*, a_size: int = len(FILE_A), b_lba: int = 25, tables: int = 10, terminator: int = 255) -> bytearray:
    """Path tables at 18 and 19, folders at 20 and 21, a file at 22, a gap at 24, a file at 25 and two tail sectors."""
    image = bytearray(28 * SIZE)

    def put(lba: int, data: bytes) -> None:
        image[lba * SIZE : lba * SIZE + len(data)] = data

    primary = bytearray(SIZE)
    primary[:6] = b"\x01CD001"
    struct.pack_into("<I", primary, 132, tables)
    struct.pack_into("<I", primary, 140, 18)
    struct.pack_into(">I", primary, 148, 19)
    primary[156:190] = record(b"\0", 20, SIZE, 2)
    put(16, bytes(primary))
    put(17, bytes((terminator,)) + b"CD001")
    put(20, dots(20) + record(b"A.BIN;1", 22, a_size) + record(b"D", 21, SIZE, 2))
    put(21, dots(21) + record(b"B.BIN;1", b_lba, SIZE) + record(b"EMPTY;1", 0, 0))
    put(22, FILE_A)
    put(25, FILE_B)
    return image


def test_spans_give_every_byte_one_home() -> None:
    disc = Iso9660(bytes(volume()))
    spans = disc.spans()
    assert [(s.kind, s.start // SIZE, s.size, s.path) for s in spans] == [
        ("system", 0, 16 * SIZE, ""),
        ("descriptor", 16, 2 * SIZE, ""),
        ("path_table", 18, SIZE, ""),
        ("path_table", 19, SIZE, ""),
        ("folder", 20, SIZE, ""),
        ("folder", 21, SIZE, "D"),
        ("file", 22, 3000, "A.BIN"),
        ("slack", 23, 2 * SIZE - 3000, "A.BIN"),
        ("gap", 24, SIZE, ""),
        ("file", 25, SIZE, "D/B.BIN"),
        ("tail", 26, 2 * SIZE, ""),
    ]
    assert b"".join(disc.span_bytes(s) for s in spans) == disc.data
    assert disc.end_sectors() == {21, 23, 25}


def test_spans_of_a_raw_disc_count_data_bytes() -> None:
    image = bytes(volume())
    raw = b"".join(write_image(image, mode=2, ends=Iso9660(image).end_sectors(), tail=26))
    disc = Iso9660(raw)
    assert disc.spans() == Iso9660(image).spans()
    assert disc.span_bytes(Span("file", 22 * SIZE + 1000, 2000)) == FILE_A[1000:]
    assert disc.read("a.bin") == FILE_A


@pytest.mark.parametrize(
    ("made", "why"),
    [
        (lambda: volume(b_lba=23), "overlap"),
        (lambda: volume(b_lba=40), "past the image"),
        (lambda: volume(tables=0), "no path table"),
        (lambda: volume(terminator=2), "no terminator"),
        (lambda: volume()[:-1], "inside a sector"),
    ],
)
def test_spans_refuse_a_broken_volume(made: Callable[[], bytearray], why: str) -> None:
    disc = Iso9660(bytes(made()))
    with pytest.raises(IsoError, match=why):
        disc.spans()


def test_a_file_in_two_extents_is_refused() -> None:
    image = volume()
    at = image.index(b"A.BIN;1") - 33 + 25
    image[at] = 0x80
    with pytest.raises(IsoError, match="more than one extent"):
        Iso9660(bytes(image))
