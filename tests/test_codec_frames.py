from __future__ import annotations

import struct
from collections.abc import Callable

import codec_fixtures
import pytest

from cakeunbake.binary import flac, huffman, zstd

PAIRS = 1176


def text() -> bytes:
    return b"".join(b"sector %d of track %d holds %d bytes; " % (i * 7 % 311, i % 5, i * i % 2048) for i in range(120))


def skewed() -> bytes:
    return bytes((i * i * 31 + i // 7) % 97 % (3 + i % 11) for i in range(3000))


def pcm() -> bytes:
    values: list[int] = []
    left = 0
    for index in range(PAIRS):
        left = max(-30000, min(30000, left + (index * index * 37 % 401) - 200))
        values += [left, left // 2 + index % 7]
    return struct.pack(f"<{len(values)}h", *values)


@pytest.mark.parametrize(("frame", "plain"), [(codec_fixtures.TEXT, text), (codec_fixtures.SKEWED, skewed)])
def test_zstd_reads_frames_of_libzstd(frame: bytes, plain: Callable[[], bytes]) -> None:
    want = plain()
    assert zstd.decompress(frame, len(want)) == want


@pytest.mark.parametrize(("kind", "symbols"), [(zstd.LITERALS, 36), (zstd.OFFSETS, 29), (zstd.MATCHES, 53)])
def test_each_predefined_table_of_zstd_fills_its_states(kind: zstd.Kind, symbols: int) -> None:
    counts = [1 if char == "-" else int(char) for char in kind.counts.replace(" ", "")]
    assert (len(counts), sum(counts)) == (symbols, 1 << kind.log)


def test_zstd_reads_raw_and_repeated_blocks() -> None:
    header = zstd.MAGIC + b"\x00\x00"
    frame = header + (3 << 3).to_bytes(3, "little") + b"abc" + ((4 << 3) | 3).to_bytes(3, "little") + b"z"
    assert zstd.decompress(frame, 7) == b"abczzzz"


@pytest.mark.parametrize(
    "frame",
    [
        b"not a frame",
        zstd.MAGIC + b"\x08\x00",
        zstd.MAGIC + b"\x00\x00" + ((9 << 3) | 1).to_bytes(3, "little") + b"short",
        zstd.MAGIC + b"\x00\x00" + ((1 << 3) | 7).to_bytes(3, "little") + b"x",
        codec_fixtures.TEXT[:200],
    ],
)
def test_zstd_refuses_broken_frames(frame: bytes) -> None:
    with pytest.raises(zstd.ZstdError):
        zstd.decompress(frame, 4660)


def test_zstd_refuses_another_size() -> None:
    with pytest.raises(zstd.ZstdError):
        zstd.decompress(codec_fixtures.SKEWED, 2999)


def test_flac_reads_frames_of_ffmpeg_in_both_byte_orders() -> None:
    little, used = flac.decode(codec_fixtures.FLAC + b"after", PAIRS, "<")
    assert little == pcm()
    assert used == len(codec_fixtures.FLAC)
    big = flac.decode(codec_fixtures.FLAC, PAIRS, ">")[0]
    assert big[0::2] == little[1::2]


def test_flac_refuses_other_bytes() -> None:
    with pytest.raises(flac.FlacError):
        flac.decode(bytes(20), PAIRS, "<")
    with pytest.raises(huffman.BitError):
        flac.decode(codec_fixtures.FLAC[:100], PAIRS, "<")
    with pytest.raises(flac.FlacError, match="more samples"):
        flac.decode(codec_fixtures.FLAC, 10, "<")


def test_huffman_refuses_bits_past_the_end() -> None:
    with pytest.raises(huffman.BitError):
        huffman.BitReader(b"\x00").zeros()
    with pytest.raises(huffman.BitError):
        huffman.Tree([2, 0], 2).decode(huffman.BitReader(b"\xff"))
    with pytest.raises(huffman.BitError):
        huffman.Tree([3, 3], 2)
