"""The pieces every blob decoder shares: verified spans, record tables, string tables and zero padding.

A span counts as decoded only after its fields write back to the bytes they were read from, so a decoder that cannot
account for a byte raises instead of claiming it.
"""

from __future__ import annotations

import struct
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from cakeunbake.plugin import PluginError

PADDING = "padding"


class BlobError(PluginError):
    """A byte range that a decoder could not account for."""


@dataclass(frozen=True)
class Span:
    """One verified range of file offsets, with the decoder that read it."""

    name: str
    start: int
    end: int
    kind: str

    def as_json(self) -> dict[str, object]:
        """The row of this span in `blobs-decoded.json`."""
        return {"start": self.start, "end": self.end, "name": self.name, "kind": self.kind, "exact": True}


def need(holds: object, message: str) -> None:
    """Raise a `BlobError` with the message unless the condition holds."""
    if not holds:
        raise BlobError(message)


def roundtrip[Fields](name: str, raw: bytes, fields: Fields, encode: Callable[[Fields], bytes]) -> Fields:
    """Require that the fields write back to exactly the bytes they were read from."""
    need(encode(fields) == raw, f"{name}: the decoded fields do not write back to the bytes")
    return fields


def records(name: str, raw: bytes, layout: struct.Struct) -> list[tuple[Any, ...]]:
    """The fields of every record of a table of fixed size records, the table size a whole count of them."""
    need(len(raw) % layout.size == 0, f"{name}: {len(raw)} bytes is not a whole count of {layout.size} byte records")
    rows = list(layout.iter_unpack(raw))
    return roundtrip(name, raw, rows, lambda found: b"".join(layout.pack(*row) for row in found))


def strings(name: str, raw: bytes) -> list[bytes]:
    """A string table: a leading NUL, then NUL terminated strings, with no byte past the last NUL."""
    need(not raw or raw.endswith(b"\0"), f"{name}: the last string is not terminated")
    parts = raw.split(b"\0")[:-1] if raw else []
    return roundtrip(name, raw, parts, lambda found: b"".join(part + b"\0" for part in found))


def string_starts(parts: Iterable[bytes]) -> set[int]:
    """Every offset at which a string of a table starts, including the offset of a tail of a longer string."""
    starts: set[int] = set()
    at = 0
    for part in parts:
        starts.update(range(at, at + len(part) + 1))
        at += len(part) + 1
    return starts


def pad_check(raw: bytes, base: int, spans: list[Span], name: str) -> list[Span]:
    """Require every byte between the spans to be zero alignment padding, and cover it with a span."""
    out: list[Span] = []
    at = base
    for span in sorted(spans, key=lambda s: (s.start, s.end)):
        need(span.start >= at, f"{name}: {span.name} overlaps the span before it")
        if span.start > at:
            need(not any(raw[at - base : span.start - base]), f"{name}: bytes before {span.name} are not zero padding")
            out.append(Span(f"{name} {PADDING}", at, span.start, PADDING))
        out.append(span)
        at = span.end
    end = base + len(raw)
    if at < end:
        need(not any(raw[at - base :]), f"{name}: the bytes after the last table are not zero padding")
        out.append(Span(f"{name} {PADDING}", at, end, PADDING))
    return out
