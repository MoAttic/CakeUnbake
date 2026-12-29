"""Nested archives of a cartridge: indexed sets, tables in byte planes and RNC packing, found by the tables of a decomp.

An indexed set is a count, then count + 1 offsets from its own start. The top bit of an offset is a mark and no part of
it. A table is a stride and a count, then one plane for each byte of a row.
"""

from __future__ import annotations

import struct
from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path

from cakeunbake import tsv
from cakeunbake.codecs import rnc
from cakeunbake.parity.contract import ParityError

WORD, HEAD = 4, 8
OFFSET = 0x7FFFFFFF


def plain(data: bytes) -> bytes:
    """The bytes without their packing."""
    return rnc.unpack(data) if data.startswith(b"RNC") else data


def members(data: bytes) -> list[bytes]:
    """The members of an indexed set."""
    data = plain(data)
    if len(data) < HEAD:
        raise ParityError(f"{len(data)} bytes are no indexed set")
    count = struct.unpack_from(">I", data)[0]
    if WORD * (count + 2) > len(data):
        raise ParityError(f"an indexed set of {count} members does not fit {len(data)} bytes")
    ends = [word & OFFSET for word in struct.unpack_from(f">{count + 1}I", data, WORD)]
    if ends != sorted(ends) or ends[-1] > len(data):
        raise ParityError("the offsets of an indexed set do not rise inside it")
    return [data[start:end] for start, end in pairwise(ends)]


def inside(data: bytes, path: Sequence[int]) -> bytes:
    """The member that a path of numbers leads to."""
    for step in path:
        found = members(data)
        if step >= len(found):
            raise ParityError(f"an indexed set of {len(found)} members has no member {step}")
        data = found[step]
    return plain(data)


def rows(data: bytes, stride: int) -> list[bytes]:
    """The rows of a table in byte planes. A table of another stride is refused, and an empty one is only its head."""
    data = plain(data)
    if len(data) == HEAD:
        return []
    found, count = struct.unpack_from(">II", data)
    if found != stride or HEAD + stride * count > len(data):
        raise ParityError(f"a table of the stride {found} with {count} rows is not one of the stride {stride}")
    planes = [data[HEAD + k * count : HEAD + (k + 1) * count] for k in range(stride)]
    return [bytes(row) for row in zip(*planes, strict=True)]


def span(table: Path, number: int) -> tuple[int, int]:
    """The place of one entry in the image, from a decomp table whose first column is its number."""
    for row in tsv.read(table):
        if next(iter(row.values())) == str(number):
            return int(row["start"], 0), int(row["end"], 0)
    raise ParityError(f"{table.name} has no entry {number}")
