"""A CHD version 5 reader for CD and DVD images with no outside program.

A CD track comes back at its exact length: CHD rounds each track up to four frames, and those frames are not on the
disc. Audio comes back in the little endian samples of a raw disc image.
"""

from __future__ import annotations

import binascii
import re
from collections.abc import Iterator
from typing import BinaryIO, NamedTuple

from cakeunbake.binary.chdcodec import FRAME, decompress
from cakeunbake.binary.chdmap import CRC_SEED, SAME, UNPACKED, ZERO, ChdError, Header, Hunk, read_header, read_map
from cakeunbake.binary.sector import USER

__all__ = ["Chd", "ChdError", "Track"]

METADATA_HEADER = 16
TAG_FIELD, LENGTH_FIELD, NEXT_FIELD = slice(0, 4), slice(5, 8), slice(8, 16)
CD_TAGS = (b"CHT2", b"CHTR")
DVD_TAG = b"DVD "
DVD = "DVD"
AUDIO = "AUDIO"
TRACK_PADDING = 4
SECTOR_SIZES = {
    AUDIO: 2352,
    "MODE1": USER,
    "MODE1_RAW": 2352,
    "MODE2": 2336,
    "MODE2_FORM1": USER,
    "MODE2_FORM2": 2324,
    "MODE2_FORM_MIX": 2336,
    "MODE2_RAW": 2352,
}
TRACK_TEXT = re.compile(rb"TRACK:(\d+) TYPE:(\S+) SUBTYPE:\S+ FRAMES:(\d+)")


class Track(NamedTuple):
    """A track: its number and type, the bytes of each sector, its sector count and its first frame in the file."""

    number: int
    kind: str
    sector_size: int
    frames: int
    start: int


def _metadata(stream: BinaryIO, header: Header) -> Iterator[tuple[bytes, bytes]]:
    """The tag and data of each metadata entry."""
    at = header.meta_at
    seen: set[int] = set()
    while at and at not in seen:
        seen.add(at)
        stream.seek(at)
        entry = stream.read(METADATA_HEADER)
        yield entry[TAG_FIELD], stream.read(int.from_bytes(entry[LENGTH_FIELD], "big"))
        at = int.from_bytes(entry[NEXT_FIELD], "big")


def _cd_tracks(entries: list[bytes]) -> list[Track]:
    parsed: list[tuple[int, str, int]] = []
    for text in entries:
        found = TRACK_TEXT.match(text)
        number, name, frames = found.groups() if found else (b"", b"", b"")
        kind = name.decode("latin-1")
        if kind not in SECTOR_SIZES:
            raise ChdError(f"a track record this reader does not know: {text!r}")
        parsed.append((int(number), kind, int(frames)))
    tracks: list[Track] = []
    start = 0
    for number, kind, frames in sorted(parsed):
        tracks.append(Track(number, kind, SECTOR_SIZES[kind], frames, start))
        start += (frames + TRACK_PADDING - 1) // TRACK_PADDING * TRACK_PADDING
    return tracks


class Chd:
    """An open CHD file. The stream stays the caller's to close."""

    def __init__(self, stream: BinaryIO) -> None:
        """Read the header, the hunk map and the track list."""
        self.stream = stream
        self.header = read_header(stream)
        self.map = read_map(stream, self.header)
        entries = list(_metadata(stream, self.header))
        cd = [data for tag, data in entries if tag in CD_TAGS]
        is_dvd = any(tag == DVD_TAG for tag, _ in entries)
        if bool(cd) == is_dvd:
            raise ChdError("the file is neither a CD nor a DVD image")
        self.is_dvd = is_dvd
        self.tracks = [Track(1, DVD, USER, self.header.logical // USER, 0)] if is_dvd else _cd_tracks(cd)
        if self.header.unit != (USER if is_dvd else FRAME):
            raise ChdError(f"units of {self.header.unit} bytes do not fit the disc type")

    def hunk(self, index: int) -> bytes:
        """One hunk, checked against its CRC."""
        entry: Hunk = self.map[index]
        if entry.kind == SAME:
            if entry.offset >= index:
                raise ChdError(f"hunk {index} copies a later one")
            return self.hunk(entry.offset)
        if entry.kind == ZERO:
            return bytes(self.header.hunk)
        self.stream.seek(entry.offset)
        data = self.stream.read(entry.length)
        if len(data) != entry.length:
            raise ChdError(f"hunk {index} ends past the file")
        out = data if entry.kind == UNPACKED else decompress(self.header.codecs[entry.kind], data, self.header.hunk)
        if entry.crc >= 0 and binascii.crc_hqx(out, CRC_SEED) != entry.crc:
            raise ChdError(f"hunk {index} fails its CRC")
        return out

    def _track(self, number: int) -> Track:
        for track in self.tracks:
            if track.number == number:
                return track
        raise ChdError(f"no track {number}")

    def chunks(self, number: int) -> Iterator[bytes]:
        """The sectors of one track in runs of one hunk, at the exact length of the track."""
        track = self._track(number)
        unit = self.header.unit
        per_hunk = self.header.hunk // unit
        frame, end = track.start, track.start + track.frames
        while frame < end:
            index, first = divmod(frame, per_hunk)
            count = min(per_hunk - first, end - frame)
            data = self.hunk(index)
            run = data[first * unit : (first + count) * unit]
            yield run if self.is_dvd else _sectors(run, track)
            frame += count


def _sectors(run: bytes, track: Track) -> bytes:
    """The sector bytes of CD frames. Audio is stored big endian."""
    out = b"".join(run[at : at + track.sector_size] for at in range(0, len(run), FRAME))
    if track.kind != AUDIO:
        return out
    swapped = bytearray(len(out))
    swapped[0::2], swapped[1::2] = out[1::2], out[0::2]
    return bytes(swapped)
