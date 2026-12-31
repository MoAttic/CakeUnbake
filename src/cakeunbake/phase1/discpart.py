"""The partition of the volume of a disc: every byte of every part of it gets one row.

The console plugin splits the programs, the tree splits its packs in `build/<v>/disc-splits.json` and names what it
decodes in `build/<v>/blobs-decoded.json`. This module names the rest: the volume, slack, gaps, the tail and filler.

`disc-splits.json` maps a file of the disc to its parts, `{"start", "size", "kind"}` by offset in the file. The parts
tile the file. A kind is `archive` for the pack format itself, or one of `[disc] blob_kinds`.

`blobs-decoded.json` of a disc is a list of `{"path", "start", "size", "exact", "fields"}`, where `fields` are
`{"name", "start", "size"}` that tile the span. Only the bytes of a named field earn credit. A field named `rest` is
bytes the decoder carries along unread. An exact entry also holds `encoded_sha256`, the hash of what the encoder
writes, which must be the hash of those bytes of the disc.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from pathlib import Path

from cakeunbake.binary.iso9660 import FILE, GAP, SLACK, TAIL, Iso9660, Span
from cakeunbake.phase1 import disc
from cakeunbake.phase1.disc import BLOBS, CONTAINER, DiscError, Row
from cakeunbake.program import Program
from cakeunbake.project import DiscSpec

ARCHIVE = "archive"
BOOT_FILE = "SYSTEM.CNF"
"""The file the console boots from: a record of the volume, not of the game."""
UNREAD = "rest"
UNIT_LIMIT = 16
"""The longest unit a filler file repeats."""
START, SIZE, KIND, NAME, PATH, EXACT, FIELDS = "start", "size", "kind", "name", "path", "exact", "fields"
ENCODED = "encoded_sha256"
PART_KEYS = frozenset({START, SIZE, KIND})
FIELD_KEYS = frozenset({NAME, START, SIZE})
ENTRY_KEYS = frozenset({PATH, START, SIZE, EXACT, FIELDS})


@dataclass(frozen=True)
class Part:
    """A checked span of a build file and every value of its object."""

    start: int
    size: int
    values: dict[str, object]


@dataclass(frozen=True)
class Inputs:
    """What a disc is split with. The first program is the boot program."""

    spec: DiscSpec
    programs: Sequence[Program]
    splits: Mapping[str, object]
    decoded: list[object]


def _load(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise DiscError(f"{path} is not valid JSON: {error}") from error


def read_object(path: Path) -> dict[str, object]:
    """The JSON object of a build file, empty when the tree writes none."""
    if not path.is_file():
        return {}
    out = _load(path)
    if not isinstance(out, dict):
        raise DiscError(f"{path} must hold a JSON object")
    return out


def read_list(path: Path) -> list[object]:
    """The JSON list of a build file, empty when the tree writes none."""
    if not path.is_file():
        return []
    out = _load(path)
    if not isinstance(out, list):
        raise DiscError(f"{path} must hold a JSON list")
    return out


def _number(value: object, least: int, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < least:
        raise DiscError(f"{where} needs a start of 0 or more and a size above 0")
    return value


def _record(item: object, keys: frozenset[str], where: str) -> Part:
    """An object with exactly the keys, its `start` and `size` whole numbers of bytes."""
    if not isinstance(item, dict) or set(item) != keys:
        raise DiscError(f"{where} takes exactly the keys {', '.join(sorted(keys))}")
    return Part(_number(item[START], 0, where), _number(item[SIZE], 1, where), item)


def _tile(parts: Iterable[Part], start: int, size: int, where: str) -> list[Part]:
    """The parts in order, refused unless they cover the span with no gap and no overlap."""
    ordered = sorted(parts, key=lambda p: p.start)
    edges = [start, *(p.start + p.size for p in ordered)]
    if [p.start for p in ordered] != edges[:-1] or edges[-1] != start + size:
        raise DiscError(f"{where}: the parts leave a byte missing or overlap")
    return ordered


def _is_uniform(data: bytes) -> bool:
    return data == data[:1] * len(data)


def _repeats(data: bytes) -> bool:
    """True when the bytes repeat one unit of at most `UNIT_LIMIT` bytes from start to end."""
    return any(data[n:] == data[:-n] for n in range(1, UNIT_LIMIT + 1))


def _names(program: bytes, name: str) -> bool:
    """True when a program holds the file name as a path of its own.

    A name that ends in a dot, such as `4.`, is also how text writes a rank and how a binary table can read. It is a
    path only behind a folder or device separator, or with its version suffix.
    """
    wanted = re.escape(name.encode("latin-1"))
    suffix = rb";\d+" if name.endswith(".") else rb"(?:;\d+)?"
    path = rb"[\\/:]" + wanted + rb"(?:;\d+)?"
    bare = rb"(?:^|\x00)" + wanted + suffix
    return re.search(rb"(?:" + path + rb"|" + bare + rb")(?=\x00)", program, re.I) is not None


def _module_rows(span: Span, program: Program, label: str) -> list[Row]:
    """The rows of one program of a file: its sections as code and data, its other bytes as container."""
    owned = Row(CONTAINER, disc.PROGRAMS, span.path, program=label, sha256=disc.digest(program.data))
    owned = replace(owned, processor=program.processor)
    out: list[Row] = []
    at = 0
    base = span.start + program.offset
    for region in sorted((r for r in program.regions if not r.nobits and r.size), key=lambda r: r.offset):
        if region.offset < at or region.offset + region.size > len(program.data):
            raise DiscError(f"{span.path}: the sections of {label} overlap or leave the program")
        out.append(replace(owned, start=base + at, size=region.offset - at))
        bucket = disc.CODE if region.code else disc.DATA
        out.append(replace(owned, bucket=bucket, kind=disc.PROGRAM, start=base + region.offset, size=region.size))
        at = region.offset + region.size
    out.append(replace(owned, start=base + at, size=len(program.data) - at))
    return [row for row in out if row.size]


def _program_rows(span: Span, group: Sequence[Program], boot: Program) -> list[Row]:
    """The code, data and container rows of a file that holds programs."""
    out: list[Row] = []
    for program in group:
        if not program.processor or program.offset + len(program.data) > span.size:
            raise DiscError(f"{span.path}: the program {program.name} names no processor or leaves its file")
        out.extend(_module_rows(span, program, program.source if program is boot else program.name))
    return _with_envelope(span, out)


def _with_envelope(span: Span, rows: list[Row]) -> list[Row]:
    """The rows plus the bytes of the file outside every program, which are the format of an IOP image."""
    rows = sorted(rows, key=lambda r: r.start)
    edges = [(span.start, span.start), *((r.start, r.start + r.size) for r in rows), (span.start + span.size,) * 2]
    holes = [
        Row(CONTAINER, disc.PROGRAMS, span.path, end, start - end)
        for (_, end), (start, _) in pairwise(edges)
        if start > end
    ]
    return [*rows, *holes]


def _with_credit(row: Row, count: int, *, is_exact: bool) -> Row:
    """The row with `count` more bytes, decoded when an encoder proves them and else an estimate."""
    if is_exact:
        return replace(row, decoded=row.decoded + count)
    return replace(row, estimate=row.estimate + count)


class _Partition:
    def __init__(self, volume: bytes, inputs: Inputs) -> None:
        self.volume = volume
        self.inputs = inputs
        self.filler = {name.upper() for name in inputs.spec.filler}
        self.groups: dict[str, list[Program]] = {}
        for program in inputs.programs:
            self.groups.setdefault(program.source, []).append(program)
        self.files: dict[str, Span] = {}
        self.matched: set[str] = set()

    def bytes_of(self, span: Span) -> bytes:
        return self.volume[span.start : span.start + span.size]

    def rows(self, span: Span) -> list[Row]:
        if span.kind == FILE:
            return self.file_rows(span)
        if span.kind in (SLACK, GAP, TAIL):
            if _is_uniform(self.bytes_of(span)):
                return [Row(CONTAINER, disc.FILL, span.path, span.start, span.size)]
            return [Row(BLOBS, disc.OTHER, span.path, span.start, span.size)]
        return [Row(CONTAINER, disc.VOLUME, span.path, span.start, span.size)]

    def file_rows(self, span: Span) -> list[Row]:
        self.files[span.path] = span
        if span.path.upper() == BOOT_FILE:
            return [Row(CONTAINER, disc.VOLUME, span.path, span.start, span.size)]
        name = span.path.rsplit("/", 1)[-1].upper()
        roles = (span.path in self.groups, name in self.filler, span.path in self.inputs.splits)
        if sum(roles) > 1:
            raise DiscError(f"{span.path} is named as more than one of a program, filler and a pack")
        is_program, is_filler, is_pack = roles
        if is_program:
            return _program_rows(span, self.groups[span.path], self.inputs.programs[0])
        if is_filler:
            return [self.filler_row(span, name)]
        if is_pack:
            return self.split_rows(span)
        return [Row(BLOBS, disc.OTHER, span.path, span.start, span.size)]

    def filler_row(self, span: Span, name: str) -> Row:
        self.matched.add(name)
        if not _repeats(self.bytes_of(span)):
            raise DiscError(f"{span.path} is no filler: it does not repeat one unit of {UNIT_LIMIT} bytes or less")
        if any(_names(program.data, name) for program in self.inputs.programs):
            raise DiscError(f"{span.path} is no filler: a program names it")
        return Row(CONTAINER, disc.FILLER, span.path, span.start, span.size)

    def split_rows(self, span: Span) -> list[Row]:
        where = f"disc-splits.json {span.path}"
        listed = self.inputs.splits[span.path]
        if not isinstance(listed, list):
            raise DiscError(f"{where} must be a list of parts")
        out: list[Row] = []
        for part in _tile([_record(item, PART_KEYS, where) for item in listed], 0, span.size, where):
            kind, start = part.values[KIND], span.start + part.start
            if kind == ARCHIVE:
                out.append(Row(CONTAINER, disc.ARCHIVES, span.path, start, part.size))
            elif isinstance(kind, str) and kind in self.inputs.spec.blob_kinds:
                out.append(Row(BLOBS, kind, span.path, start, part.size))
            else:
                raise DiscError(f"{where}: {kind!r} is not {ARCHIVE} or a kind of [disc] blob_kinds")
        return out

    def check_claims(self) -> None:
        """Every program, pack and filler name of the project names a file of the disc."""
        unknown = sorted((set(self.groups) | set(self.inputs.splits)) - set(self.files))
        unmatched = sorted(self.filler - self.matched)
        if unknown or unmatched:
            raise DiscError(f"the disc holds no file for: {', '.join([*unknown, *unmatched])}")

    def credited(self, rows: list[Row]) -> list[Row]:
        """The rows with the credit of the decoded entries. No two entries share a byte."""
        taken: list[tuple[int, int]] = []
        blobs = [(i, r) for i, r in enumerate(rows) if r.bucket == BLOBS]
        for item in self.inputs.decoded:
            entry, path, start = self.entry_at(item)
            end = start + entry.size
            inside = (i for i, r in blobs if r.path == path and r.start <= start and end <= r.start + r.size)
            held = next(inside, None)
            if held is None or any(start < b and a < end for a, b in taken):
                raise DiscError(f"blobs-decoded.json {path}: the span is no blob of its own on the disc")
            taken.append((start, end))
            count = self.named_bytes(entry, path, start)
            rows[held] = _with_credit(rows[held], count, is_exact=entry.values[EXACT] is True)
        return rows

    def entry_at(self, item: object) -> tuple[Part, str, int]:
        """A checked decoded entry, its file and the volume offset it starts at."""
        where = "a blobs-decoded.json entry"
        is_exact = isinstance(item, dict) and item.get(EXACT) is True
        entry = _record(item, ENTRY_KEYS | ({ENCODED} if is_exact else frozenset()), where)
        path = entry.values[PATH]
        if not isinstance(entry.values[EXACT], bool) or not isinstance(path, str) or path not in self.files:
            raise DiscError(f"{where} needs exact true or false and a path of a file of the disc")
        return entry, path, self.files[path].start + entry.start

    def named_bytes(self, entry: Part, path: str, start: int) -> int:
        """The bytes of the named fields of an entry, once an exact one is proven by its encoder."""
        where = f"blobs-decoded.json {path} at {entry.start}"
        listed = entry.values[FIELDS]
        if not isinstance(listed, list):
            raise DiscError(f"{where} needs a list of fields")
        parts = _tile([_record(f, FIELD_KEYS, where) for f in listed], entry.start, entry.size, where)
        if not all(isinstance(f.values[NAME], str) and f.values[NAME] for f in parts):
            raise DiscError(f"{where}: every field needs a name")
        if entry.values[EXACT] and entry.values[ENCODED] != disc.digest(self.volume[start : start + entry.size]):
            raise DiscError(f"{where} claims exact, but its encoder does not write the bytes of the disc")
        return sum(f.size for f in parts if f.values[NAME] != UNREAD)


def partition(raw: bytes, inputs: Inputs) -> list[Row]:
    """The rows of `disc.tsv` of a raw disc."""
    volume = disc.volume_of(raw)
    spans = Iso9660(volume).spans()
    made = _Partition(volume, inputs)
    rows = [row for span in spans for row in made.rows(span)]
    made.check_claims()
    return [*disc.headers(raw, volume, inputs.programs[0].source), *made.credited(rows)]
