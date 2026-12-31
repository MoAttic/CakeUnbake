"""The whole disc partition and `disc.tsv`, the tracked list of where every byte of a disc belongs.

A raw CD disc is its sectors of 2352 bytes. The 304 bytes of each sector beside its data are framing. The 2048 data
bytes of all sectors hold an ISO 9660 volume, and every one of them sits in exactly one row of code, data, blobs or
container. A gap or an overlap of one byte stops the run. `start` counts data bytes, not raw ones.

The first rows are totals: `disc` is the raw disc, `iso` its data bytes and `framing` the rest. `iso` also names the
boot program.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import astuple, dataclass, fields
from pathlib import Path

from cakeunbake import tsv
from cakeunbake.binary.chd import Chd
from cakeunbake.binary.iso9660 import Iso9660
from cakeunbake.binary.sector import (
    DATA_AT,
    FORM2_BIT,
    MODE2,
    MODE_AT,
    SECTOR,
    SUBMODE,
    SYNC,
    USER,
    XA_DATA_AT,
    write_image,
)
from cakeunbake.project import ProjectError

FRAMING_PER_SECTOR = SECTOR - USER
DISC, ISO = "disc", "iso"
CODE, DATA, BLOBS, CONTAINER = "code", "data", "blobs", "container"
FRAMING, VOLUME, PROGRAMS, ARCHIVES, FILLER, FILL = "framing", "volume", "programs", "archives", "filler", "fill"
CONTAINER_KINDS = (FRAMING, VOLUME, PROGRAMS, ARCHIVES, FILLER, FILL)
MEDIA = "cd"
PROGRAM = "program"
"""The kind of a code or data row."""
OTHER = "other"
"""The kind of a blob no decoder has a role for. It earns no credit."""
HEADER_ROWS = 3


class DiscError(ProjectError):
    """A disc whose bytes do not all have one home, or a claim about them that is false."""


@dataclass(frozen=True)
class Row:
    """One line of `disc.tsv`."""

    bucket: str
    kind: str
    path: str = ""
    start: int = 0
    size: int = 0
    decoded: int = 0
    estimate: int = 0
    program: str = ""
    processor: str = ""
    sha256: str = ""


COLUMNS = tuple(f.name for f in fields(Row))
NUMBERS = frozenset({"start", "size", "decoded", "estimate"})


def digest(data: bytes) -> str:
    """The hash of record of a disc and its programs."""
    return hashlib.sha256(data).hexdigest()


def read_raw(path: Path) -> bytes:
    """The raw sectors of a CHD, a BIN or an ISO of a CD. The hash of the disc judges the result."""
    suffix = path.suffix.lower()
    if suffix == ".chd":
        with path.open("rb") as stream:
            image = Chd(stream)
            if image.is_dvd or len(image.tracks) != 1:
                raise DiscError(f"{path} is not a CD image of one track")
            return b"".join(image.chunks(image.tracks[0].number))
    data = path.read_bytes()
    if suffix != ".iso":
        return data
    volume = Iso9660(data)
    spans = volume.spans()
    tail = spans[-1].start // USER if spans[-1].kind == "tail" else len(data) // USER
    return b"".join(write_image(data, mode=MODE2, ends=volume.end_sectors(), tail=tail))


def volume_of(raw: bytes) -> bytes:
    """The 2048 data bytes of every sector. A form 2 sector holds other data and is refused."""
    if not raw or len(raw) % SECTOR:
        raise DiscError(f"a raw disc is whole sectors of {SECTOR} bytes, not {len(raw)} bytes")
    view = memoryview(raw)
    out = bytearray()
    for at in range(0, len(raw), SECTOR):
        is_mode2 = raw[at + MODE_AT] == MODE2
        is_form2 = is_mode2 and bool(raw[at + DATA_AT + SUBMODE] & FORM2_BIT)
        is_unsynced = view[at : at + len(SYNC)] != SYNC
        if is_unsynced or is_form2:
            raise DiscError(f"sector {at // SECTOR} is no sector of 2048 data bytes")
        data_at = at + (XA_DATA_AT if is_mode2 else DATA_AT)
        out += view[data_at : data_at + USER]
    return bytes(out)


def headers(raw: bytes, volume: bytes, boot: str) -> list[Row]:
    """The total rows of a disc."""
    return [
        Row(DISC, MEDIA, size=len(raw), sha256=digest(raw)),
        Row(ISO, MEDIA, size=len(volume), program=boot, sha256=digest(volume)),
        Row(CONTAINER, FRAMING, size=len(raw) - len(volume)),
    ]


def _check_headers(rows: Sequence[Row], disc_hash: str) -> None:
    expected = ((DISC, MEDIA), (ISO, MEDIA), (CONTAINER, FRAMING))
    if tuple((r.bucket, r.kind) for r in rows[:HEADER_ROWS]) != expected:
        raise DiscError("disc.tsv does not open with the disc, iso and framing rows")
    disc, iso, framing = rows[:HEADER_ROWS]
    if disc.sha256 != disc_hash:
        raise DiscError(f"the disc hashes to {disc.sha256}, not to the disc_hash {disc_hash}")
    if iso.size % USER or framing.size != iso.size // USER * FRAMING_PER_SECTOR:
        raise DiscError("the framing does not fit the sectors of the volume")
    if disc.size != iso.size + framing.size:
        raise DiscError(f"framing and volume take {iso.size + framing.size} of {disc.size} disc bytes")


def _check_row(row: Row) -> None:
    where = f"the row at byte {row.start} ({row.path or row.kind})"
    kinds = {CODE: (PROGRAM,), DATA: (PROGRAM,), CONTAINER: CONTAINER_KINDS[1:]}
    if row.bucket != BLOBS and row.kind not in kinds.get(row.bucket, ()):
        raise DiscError(f"{where} has the unknown bucket and kind {row.bucket} {row.kind}")
    credit = row.decoded + row.estimate
    if row.size <= 0 or min(row.decoded, row.estimate) < 0 or credit > (row.size if row.bucket == BLOBS else 0):
        raise DiscError(f"{where} claims a size or a credit it cannot hold")
    if row.bucket in (CODE, DATA) and not all((row.program, row.processor, row.sha256)):
        raise DiscError(f"{where} names no program, processor and hash")


def check(rows: Sequence[Row], disc_hash: str) -> None:
    """Refuse rows that do not add up to exactly the raw disc of `disc_hash`."""
    _check_headers(rows, disc_hash)
    at = 0
    for row in sorted(rows[HEADER_ROWS:], key=lambda r: r.start):
        _check_row(row)
        if row.start > at:
            raise DiscError(f"{row.start - at} bytes at byte {at} of the volume are missing from the rows")
        if row.start < at:
            raise DiscError(f"two rows overlap at byte {row.start} of the volume")
        at += row.size
    if at != rows[1].size:
        raise DiscError(f"the rows hold {at} of {rows[1].size} volume bytes: bytes are missing or past the end")


def write(path: Path, rows: Sequence[Row]) -> None:
    """Write the tracked `disc.tsv` of a version."""
    tsv.write(path, COLUMNS, [astuple(row) for row in rows])


def read(path: Path) -> list[Row]:
    """The rows of `disc.tsv`, refused unless every line holds exactly the columns."""
    if not path.is_file():
        raise DiscError(f"{path} is not there: run cakeunbake report on a machine with the disc")
    head, *lines = path.read_text(encoding="utf-8").splitlines() or [""]
    if tuple(head.split("\t")) != COLUMNS:
        raise DiscError(f"{path} does not hold the columns {', '.join(COLUMNS)}")
    rows = []
    for number, line in enumerate(lines, 2):
        cells = line.split("\t")
        try:
            values = {c: int(v) if c in NUMBERS else v for c, v in zip(COLUMNS, cells, strict=True)}
        except ValueError as error:
            raise DiscError(f"{path}:{number} does not read: {error}") from error
        rows.append(Row(**values))  # type: ignore[arg-type]
    return rows
