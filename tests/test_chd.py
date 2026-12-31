from __future__ import annotations

import io
import struct

import pytest
import synth_chd as make

from cakeunbake.binary.chd import Chd, ChdError
from cakeunbake.binary.sector import write_mode2

SUB = bytes(2 * make.SUBCODE)
DVD = [(b"DVD ", b"\0")]


def frames(sectors: bytes, subcode: bytes = SUB) -> bytes:
    """The plain bytes of a CD hunk."""
    return b"".join(
        sectors[i * make.SECTOR : (i + 1) * make.SECTOR] + subcode[i * make.SUBCODE : (i + 1) * make.SUBCODE]
        for i in range(len(sectors) // make.SECTOR)
    )


def mode2(lba: int) -> bytes:
    return write_mode2(lba, bytes((0, 0, 8, 0)), bytes((lba + 1,)) * 2048)


def stripped(sector: bytes) -> bytes:
    """A sector as chdman packs it: no sync and no parity."""
    return bytes(12) + sector[12:0x81C] + bytes(make.SECTOR - 0x81C)


def test_cd_tracks_come_back_at_their_exact_length() -> None:
    data = [mode2(lba) for lba in range(3)]
    pairs = [(n, -n) for n in range(1176)]
    audio = b"".join(struct.pack(">hh", *pair) for pair in pairs)
    hunks = [
        (0, make.cd_block(make.lzma_raw, stripped(data[0]) + stripped(data[1]), SUB, 3), frames(data[0] + data[1])),
        (1, make.cd_block(make.deflate, data[2] + bytes(make.SECTOR), SUB), frames(data[2] + bytes(make.SECTOR))),
        (2, make.flac_frame(pairs) + make.deflate(SUB), frames(audio)),
        (3, make.cd_block(make.zstd_raw, data[0] + data[1], SUB, 0, make.zstd_raw), frames(data[0] + data[1])),
    ]
    tags = [make.cd_track(2, "AUDIO", 2), make.cd_track(1, "MODE2_RAW", 3), make.cd_track(3, "MODE2_RAW", 1)]
    disc = Chd(make.compressed([b"cdlz", b"cdzl", b"cdfl", b"cdzs"], make.FRAME, hunks, tags))
    assert [(t.number, t.kind, t.frames, t.start) for t in disc.tracks] == [
        (1, "MODE2_RAW", 3, 0),
        (2, "AUDIO", 2, 4),
        (3, "MODE2_RAW", 1, 8),
    ]
    assert b"".join(disc.chunks(1)) == b"".join(data)
    assert b"".join(disc.chunks(2)) == b"".join(struct.pack("<hh", *pair) for pair in pairs)


def test_a_cooked_track_gives_its_data_bytes() -> None:
    plain = frames(b"".join(bytes((n,)) * 2048 + bytes(304) for n in (1, 2)))
    disc = Chd(make.compressed([b"cdzl"], make.FRAME, [(make.NONE, plain, plain)], [make.cd_track(1, "MODE1", 2)]))
    assert b"".join(disc.chunks(1)) == b"\x01" * 2048 + b"\x02" * 2048


def test_dvd_hunks_of_every_plain_codec() -> None:
    plain = [bytes((n * 7 + i) % 251 for i in range(4096)) for n in range(4)]
    codecs = [b"lzma", b"zlib", b"huff", b"zstd"]
    packers = [make.lzma_raw, make.deflate, make.huff, make.zstd_raw]
    hunks = [(at, packers[at](one), one) for at, one in enumerate(plain)]
    copies = [(make.SAME, 1), (make.AGAIN, 1), (make.NEXT, 2)]
    disc = Chd(make.compressed(codecs, 2048, [*hunks, (make.NONE, plain[0], plain[0]), *copies], DVD))
    assert disc.is_dvd
    assert [(t.kind, t.frames) for t in disc.tracks] == [("DVD", 16)]
    assert b"".join(disc.chunks(1)) == b"".join([*plain, plain[0], plain[1], plain[1], plain[2]])


@pytest.mark.parametrize(("order", "form"), [(b"L", "<hh"), (b"B", ">hh")])
def test_dvd_flac_names_its_byte_order(order: bytes, form: str) -> None:
    pairs = [(n * 3, n - 500) for n in range(512)]
    plain = b"".join(struct.pack(form, *pair) for pair in pairs)
    disc = Chd(make.compressed([b"flac"], 2048, [(0, order + make.flac_frame(pairs), plain)], DVD))
    assert b"".join(disc.chunks(1)) == plain


def test_an_uncompressed_file_leaves_zero_hunks_out() -> None:
    one = b"x" * 4096
    disc = Chd(make.uncompressed(2048, [one, b""], DVD))
    assert b"".join(disc.chunks(1)) == one + bytes(4096)


def small(codec: bytes = b"zlib", block: bytes = b"", tags: make.Tags | None = None) -> io.BytesIO:
    plain = b"y" * 4096
    return make.compressed([codec], 2048, [(0, block or make.deflate(plain), plain)], DVD if tags is None else tags)


@pytest.mark.parametrize(
    ("image", "why"),
    [
        (small(block=make.deflate(b"z" * 4096)), "fails its CRC"),
        (small(block=b"\xff\xff\xff"), "broken"),
        (small(block=make.deflate(b"y" * 10)), "not 4096"),
        (small(codec=b"avhu"), "does not know"),
        (small(codec=b"flac", block=b"Xabc"), "byte order"),
    ],
)
def test_a_wrong_hunk_is_refused(image: io.BytesIO, why: str) -> None:
    with pytest.raises(ChdError, match=why):
        list(Chd(image).chunks(1))


@pytest.mark.parametrize(
    ("tags", "why"),
    [
        ([], "neither a CD nor a DVD"),
        ([make.cd_track(1, "MODE9", 1)], "track record"),
        ([make.cd_track(1, "MODE1", 1)], "do not fit"),
    ],
)
def test_a_wrong_track_list_is_refused(tags: make.Tags, why: str) -> None:
    with pytest.raises(ChdError, match=why):
        Chd(small(tags=tags))


@pytest.mark.parametrize(
    ("at", "value", "why"),
    [(0, b"X", "no CHD"), (15, b"\x04", "version 4"), (104, b"\x01", "parent"), (59, b"\x07", "whole units")],
)
def test_a_wrong_header_is_refused(at: int, value: bytes, why: str) -> None:
    image = bytearray(small().getvalue())
    image[at : at + 1] = value
    with pytest.raises(ChdError, match=why):
        Chd(io.BytesIO(bytes(image)))


def test_a_damaged_map_and_a_missing_track_are_refused() -> None:
    image = bytearray(small().getvalue())
    map_at = int.from_bytes(image[40:48], "big")
    image[map_at + 10] ^= 1
    with pytest.raises(ChdError, match="map fails"):
        Chd(io.BytesIO(bytes(image)))
    with pytest.raises(ChdError, match="no track 2"):
        list(Chd(small()).chunks(2))
