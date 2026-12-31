"""The codecs of CHD hunks: LZMA, Deflate, Huffman, FLAC and Zstandard, plain or in their CD forms.

A CD hunk holds frames of one 2352 byte sector and 96 subchannel bytes. Its CD codecs pack the two apart and drop the
sync and parity of each sector that a bit at the start of the block marks.
"""

from __future__ import annotations

import lzma
import zlib
from collections.abc import Callable

from cakeunbake.binary import flac, huffman, zstd
from cakeunbake.binary.chdmap import ChdError
from cakeunbake.binary.sector import SECTOR, restore_ecc

SUBCODE = 96
BYTE = 8
FRAME = SECTOR + SUBCODE
DICTIONARY = 1 << 26
LZMA_FILTERS = [{"id": lzma.FILTER_LZMA1, "dict_size": DICTIONARY, "lc": 3, "lp": 0, "pb": 2}]
RAW_DEFLATE = -15
WIDE_HUNK = 1 << 16
SHORT_LENGTH, LONG_LENGTH = 2, 3
PAIR_BYTES = 4
BYTE_ORDERS = {b"L": "<", b"B": ">"}


def _lzma(data: bytes, size: int) -> bytes:
    return lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=LZMA_FILTERS).decompress(data, size)


def _deflate(data: bytes, size: int) -> bytes:
    return zlib.decompressobj(RAW_DEFLATE).decompress(data, size)


def _flac(data: bytes, size: int) -> bytes:
    """FLAC with its byte order in front."""
    order = BYTE_ORDERS.get(data[:1])
    if order is None:
        raise ChdError("a FLAC hunk that names no byte order")
    return flac.decode(data[1:], size // PAIR_BYTES, order)[0]


Codec = Callable[[bytes, int], bytes]
PLAIN: dict[bytes, Codec] = {
    b"lzma": _lzma,
    b"zlib": _deflate,
    b"huff": huffman.decode_bytes,
    b"flac": _flac,
    b"zstd": zstd.decompress,
}
CD_PACKED: dict[bytes, tuple[Codec, Codec]] = {
    b"cdlz": (_lzma, _deflate),
    b"cdzl": (_deflate, _deflate),
    b"cdzs": (zstd.decompress, zstd.decompress),
}
"""The codec of the sectors and the codec of the subchannel bytes."""
CD_FLAC = b"cdfl"


def _join(sectors: bytes, subcode: bytes, marks: bytes) -> bytes:
    """Frames again from the two streams, with the sync and parity the packer dropped."""
    out = bytearray()
    for frame in range(len(sectors) // SECTOR):
        sector = bytearray(sectors[frame * SECTOR : (frame + 1) * SECTOR])
        if marks and marks[frame // BYTE] >> (frame % BYTE) & 1:
            restore_ecc(sector)
        out += sector + subcode[frame * SUBCODE : (frame + 1) * SUBCODE]
    return bytes(out)


def _cd_packed(codec: bytes, data: bytes, hunk: int) -> bytes:
    """A CD hunk of a general codec: the parity bits, the length of the sector stream, then both streams."""
    frames = hunk // FRAME
    marks = data[: (frames + BYTE - 1) // BYTE]
    width = SHORT_LENGTH if hunk < WIDE_HUNK else LONG_LENGTH
    body = len(marks) + width
    end = body + int.from_bytes(data[len(marks) : body], "big")
    sectors, subcode = CD_PACKED[codec]
    return _join(sectors(data[body:end], frames * SECTOR), subcode(data[end:], frames * SUBCODE), marks)


def _cd_flac(data: bytes, hunk: int) -> bytes:
    """A CD audio hunk: FLAC frames of big endian samples, then the subchannel bytes."""
    frames = hunk // FRAME
    sectors, used = flac.decode(data, frames * SECTOR // PAIR_BYTES, ">")
    return _join(sectors, _deflate(data[used:], frames * SUBCODE), b"")


def decompress(codec: bytes, data: bytes, hunk: int) -> bytes:
    """The `hunk` bytes a block of one codec holds."""
    try:
        if codec in PLAIN:
            out = PLAIN[codec](data, hunk)
        elif codec in CD_PACKED:
            out = _cd_packed(codec, data, hunk)
        elif codec == CD_FLAC:
            out = _cd_flac(data, hunk)
        else:
            raise ChdError(f"a codec this reader does not know: {codec!r}")
    except (lzma.LZMAError, zlib.error, huffman.BitError, flac.FlacError, zstd.ZstdError) as error:
        raise ChdError(f"a broken {codec!r} hunk: {error}") from error
    if len(out) != hunk:
        raise ChdError(f"a {codec!r} hunk of {len(out)} bytes and not {hunk}")
    return out
