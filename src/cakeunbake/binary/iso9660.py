"""An ISO 9660 volume in 2048 byte sectors or in raw 2352 byte sectors (mode 1, or mode 2 form 1).

`spans` gives every byte of the volume exactly one home. Its offsets count the 2048 data bytes of each sector.
"""

from __future__ import annotations

import hashlib
import struct
from collections.abc import Iterator
from dataclasses import dataclass

from cakeunbake.binary.sector import DATA_AT, MODE1, MODE_AT, SECTOR, SYNC, USER, XA_DATA_AT

PRIMARY_AT = 16
PRIMARY, TERMINATOR = 1, 255
STANDARD_ID = b"CD001"
ID_FIELD = slice(1, 6)
SYSTEM_FIELD, VOLUME_FIELD = slice(8, 40), slice(40, 72)
ROOT_FIELD = slice(156, 190)
TABLE_SIZE_AT = 132
LITTLE_TABLES_AT, BIG_TABLES_AT = 140, 148
OPTIONAL_COPY = 4
RECORD_EXTENT, RECORD_SIZE, RECORD_FLAGS, RECORD_NAME_LENGTH, RECORD_NAME = 2, 10, 25, 32, 33
FOLDER_FLAG, MORE_EXTENTS_FLAG = 0x02, 0x80
SELF_AND_PARENT = (b"\x00", b"\x01")
DEEPEST = 32
TEXT_ENCODING = "latin-1"

SYSTEM, DESCRIPTOR, PATH_TABLE, FOLDER = "system", "descriptor", "path_table", "folder"
FILE, SLACK, GAP, TAIL = "file", "slack", "gap", "tail"


class IsoError(ValueError):
    """The bytes hold no ISO 9660 volume, or one whose parts overlap or run past the image."""


@dataclass(frozen=True)
class Entry:
    """A file or folder of the volume."""

    path: str
    lba: int
    size: int
    folder: bool


@dataclass(frozen=True)
class Span:
    """A run of bytes of one kind. A file and its slack carry the path of the file, a folder its own."""

    kind: str
    start: int
    size: int
    path: str = ""


def _number(data: bytes, at: int, order: str = "<") -> int:
    value: int = struct.unpack_from(f"{order}I", data, at)[0]
    return value


def _whole(size: int) -> int:
    """A size rounded up to whole sectors."""
    return (size + USER - 1) // USER * USER


class Iso9660:
    """A volume read from bytes. Paths use forward slashes and drop the `;1` version suffix."""

    def __init__(self, data: bytes) -> None:
        """Read the primary descriptor and every folder."""
        self.data = data
        if data[: len(SYNC)] == SYNC:
            self.sector_size = SECTOR
            self.user_offset = DATA_AT if data[MODE_AT] == MODE1 else XA_DATA_AT
        else:
            self.sector_size = USER
            self.user_offset = 0
        self.primary = self.sector(PRIMARY_AT)
        if self.primary[ID_FIELD] != STANDARD_ID or self.primary[0] != PRIMARY:
            raise IsoError(f"no primary volume descriptor at sector {PRIMARY_AT}")
        self.system_id = self.primary[SYSTEM_FIELD].decode(TEXT_ENCODING).strip()
        self.volume_id = self.primary[VOLUME_FIELD].decode(TEXT_ENCODING).strip()
        root = self.primary[ROOT_FIELD]
        self.root = Entry("", _number(root, RECORD_EXTENT), _number(root, RECORD_SIZE), True)
        self.entries: list[Entry] = []
        self._walk(self.root, "", 0)

    def sector(self, lba: int) -> bytes:
        """The 2048 data bytes of a sector."""
        start = lba * self.sector_size + self.user_offset
        return self.data[start : start + USER]

    def extent(self, lba: int, size: int) -> bytes:
        """`size` data bytes from the start of a sector."""
        if self.sector_size == USER:
            return self.data[lba * USER : lba * USER + size]
        out = bytearray()
        for i in range(_whole(size) // USER):
            out += self.sector(lba + i)
        return bytes(out[:size])

    def _walk(self, folder: Entry, prefix: str, depth: int) -> None:
        if depth > DEEPEST:
            raise IsoError(f"folders nest deeper than {DEEPEST}")
        for name, record in self._records(folder):
            path = prefix + name.decode(TEXT_ENCODING).split(";")[0]
            flags = record[RECORD_FLAGS]
            if flags & MORE_EXTENTS_FLAG:
                raise IsoError(f"{path} lies in more than one extent")
            is_folder = bool(flags & FOLDER_FLAG)
            entry = Entry(path, _number(record, RECORD_EXTENT), _number(record, RECORD_SIZE), is_folder)
            self.entries.append(entry)
            if is_folder:
                self._walk(entry, path + "/", depth + 1)

    def _records(self, folder: Entry) -> Iterator[tuple[bytes, bytes]]:
        """The name and record of each child of a folder."""
        data = self.extent(folder.lba, folder.size)
        at = 0
        while at < len(data):
            length = data[at]
            if not length:
                at = _whole(at + 1)
                continue
            record = data[at : at + length]
            name = record[RECORD_NAME : RECORD_NAME + record[RECORD_NAME_LENGTH]]
            at += length
            if name not in SELF_AND_PARENT:
                yield name, record

    def files(self) -> list[Entry]:
        """Every file of the volume."""
        return [e for e in self.entries if not e.folder]

    def read(self, path: str) -> bytes:
        """The bytes of a file, named without case."""
        wanted = path.lstrip("/").upper()
        for entry in self.files():
            if entry.path.upper() == wanted:
                return self.extent(entry.lba, entry.size)
        raise FileNotFoundError(path)

    def sha256(self, entry: Entry) -> str:
        """The hash of a file."""
        return hashlib.sha256(self.extent(entry.lba, entry.size)).hexdigest()

    def _descriptors(self) -> Span:
        lba = PRIMARY_AT
        while True:
            head = self.sector(lba)
            if head[ID_FIELD] != STANDARD_ID:
                raise IsoError("the volume descriptors have no terminator")
            lba += 1
            if head[0] == TERMINATOR:
                return Span(DESCRIPTOR, PRIMARY_AT * USER, (lba - PRIMARY_AT) * USER)

    def _path_tables(self) -> Iterator[Span]:
        """The little and big endian tables, each with its optional copy, in whole sectors."""
        size = _number(self.primary, TABLE_SIZE_AT)
        places = [
            _number(self.primary, at + copy, order)
            for at, order in ((LITTLE_TABLES_AT, "<"), (BIG_TABLES_AT, ">"))
            for copy in (0, OPTIONAL_COPY)
        ]
        if not size or not places[0] or not places[2]:
            raise IsoError("the volume names no path table")
        for lba in places:
            if lba:
                yield Span(PATH_TABLE, lba * USER, _whole(size))

    def _claims(self) -> Iterator[Span]:
        """The spans the volume itself names."""
        yield Span(SYSTEM, 0, PRIMARY_AT * USER)
        yield self._descriptors()
        yield from self._path_tables()
        yield Span(FOLDER, self.root.lba * USER, _whole(self.root.size))
        seen: set[tuple[int, int]] = set()
        for entry in self.entries:
            if entry.folder:
                yield Span(FOLDER, entry.lba * USER, _whole(entry.size), entry.path)
            # Two names for one extent share its bytes, which count once.
            elif entry.size and (entry.lba, entry.size) not in seen:
                seen.add((entry.lba, entry.size))
                yield Span(FILE, entry.lba * USER, entry.size, entry.path)
                if entry.size % USER:
                    end = entry.lba * USER + entry.size
                    yield Span(SLACK, end, _whole(end) - end, entry.path)

    def spans(self) -> list[Span]:
        """Every byte of the volume in order. Unclaimed bytes are gaps, and the tail after the last claim."""
        total = len(self.data) // self.sector_size * USER
        out: list[Span] = []
        at = 0
        for span in sorted(self._claims(), key=lambda one: one.start):
            if span.start < at:
                raise IsoError(f"two parts of the volume overlap at byte {span.start}")
            if span.start > at:
                out.append(Span(GAP, at, span.start - at))
            out.append(span)
            at = span.start + span.size
        if at > total or len(self.data) % self.sector_size:
            raise IsoError("the volume runs past the image or ends inside a sector")
        if at < total:
            out.append(Span(TAIL, at, total - at))
        return out

    def span_bytes(self, span: Span) -> bytes:
        """The data bytes of a span."""
        lba, skip = divmod(span.start, USER)
        return self.extent(lba, skip + span.size)[skip:]

    def end_sectors(self) -> frozenset[int]:
        """The last sector of each file and of the last folder, which a CD-ROM XA subheader marks."""
        folders = [self.root, *(one for one in self.entries if one.folder)]
        marked = [max(folders, key=lambda one: one.lba), *(one for one in self.files() if one.size)]
        return frozenset(one.lba + _whole(one.size) // USER - 1 for one in marked)
