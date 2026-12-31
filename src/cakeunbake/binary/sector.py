"""The 2352 byte CD sector: its sync, address, subheader and check codes (ECMA-130 and CD-ROM XA).

`check` refuses a sector with a wrong field, and the writers make a whole sector from its data block.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator
from operator import itemgetter
from typing import Literal

SECTOR = 2352
USER = 2048
FORM2_USER = 2324
SYNC = b"\x00" + b"\xff" * 10 + b"\x00"
BYTE, BYTE_VALUES = 8, 256
TOP_BIT, BYTE_MASK = 0x80, 0xFF
ORDER: Literal["little"] = "little"

MODE1, MODE2 = 1, 2
MODE_AT = 15
ADDRESS_AT, DATA_AT = 12, 16
SUBHEADER = 4
XA_DATA_AT = DATA_AT + 2 * SUBHEADER
SUBMODE = 2
FORM2_BIT = 0x20
EDC_BYTES = 4
MODE1_EDC_AT = DATA_AT + USER
MODE1_ECC_GAP = bytes(8)
FORM1_EDC_AT = XA_DATA_AT + USER
FORM2_EDC_AT = XA_DATA_AT + FORM2_USER
P_AT, Q_AT = 0x81C, 0x8C8

PLAIN_SUBMODE, LAST_SUBMODE = 0x08, 0x89
FRAMES_PER_SECOND, SECONDS_PER_MINUTE = 75, 60
LEAD_IN = 150

GF_POLYNOMIAL = 0x11D
EDC_POLYNOMIAL = 0xD8018001


class SectorError(ValueError):
    """A sector with a wrong field, or a data block no sector can hold."""


def _gf_tables() -> tuple[bytes, bytes]:
    """Times two in GF(256), and the inverse of times three."""
    forward, backward = bytearray(BYTE_VALUES), bytearray(BYTE_VALUES)
    for value in range(BYTE_VALUES):
        doubled = ((value << 1) ^ (GF_POLYNOMIAL if value & TOP_BIT else 0)) & BYTE_MASK
        forward[value] = doubled
        backward[value ^ doubled] = value
    return bytes(forward), bytes(backward)


def _edc_table() -> list[int]:
    out = []
    for value in range(BYTE_VALUES):
        code = value
        for _ in range(BYTE):
            code = (code >> 1) ^ EDC_POLYNOMIAL if code & 1 else code >> 1
        out.append(code)
    return out


FORWARD, BACKWARD = _gf_tables()
EDC_TABLE = _edc_table()


class _Parity:
    """One of the two Reed-Solomon passes. Each getter picks the next byte of every row at once."""

    def __init__(self, majors: int, minors: int, major_step: int, minor_step: int) -> None:
        size = majors * minors
        starts = [(major >> 1) * major_step + (major & 1) for major in range(majors)]
        self.majors = majors
        self.getters = [itemgetter(*((at + minor * minor_step) % size for at in starts)) for minor in range(minors)]

    def codes(self, source: bytes) -> bytes:
        first = second = bytes(self.majors)
        for getter in self.getters:
            column = bytes(getter(source))
            first = _xor(first, column).translate(FORWARD)
            second = _xor(second, column)
        first = _xor(first.translate(FORWARD), second).translate(BACKWARD)
        return first + _xor(first, second)


def _xor(one: bytes, other: bytes) -> bytes:
    value = int.from_bytes(one, ORDER) ^ int.from_bytes(other, ORDER)
    return value.to_bytes(len(one), ORDER)


P_PARITY = _Parity(86, 24, 2, 86)
Q_PARITY = _Parity(52, 43, 86, 88)


def restore_ecc(sector: bytearray) -> None:
    """Write the sync and the P and Q parity of a sector. Mode 2 computes them with a zero address."""
    sector[: len(SYNC)] = SYNC
    address = bytes(sector[ADDRESS_AT:DATA_AT])
    if sector[MODE_AT] == MODE2:
        sector[ADDRESS_AT:DATA_AT] = bytes(len(address))
    sector[P_AT:Q_AT] = P_PARITY.codes(bytes(sector[ADDRESS_AT:]))
    sector[Q_AT:SECTOR] = Q_PARITY.codes(bytes(sector[ADDRESS_AT:]))
    sector[ADDRESS_AT:DATA_AT] = address


def edc(data: bytes) -> bytes:
    """The four byte error detection code."""
    code = 0
    for byte in data:
        code = (code >> BYTE) ^ EDC_TABLE[(code ^ byte) & BYTE_MASK]
    return code.to_bytes(EDC_BYTES, ORDER)


def address(lba: int) -> bytes:
    """The minute, second and frame of a logical block in binary coded decimal."""
    seconds, frame = divmod(lba + LEAD_IN, FRAMES_PER_SECOND)
    minute, second = divmod(seconds, SECONDS_PER_MINUTE)
    return bytes.fromhex(f"{minute:02}{second:02}{frame:02}")


def _head(lba: int, mode: int) -> bytearray:
    sector = bytearray(SECTOR)
    sector[: len(SYNC)] = SYNC
    sector[ADDRESS_AT:MODE_AT] = address(lba)
    sector[MODE_AT] = mode
    return sector


def write_mode1(lba: int, data: bytes) -> bytes:
    """A Mode 1 sector of 2048 data bytes."""
    if len(data) != USER:
        raise SectorError(f"a Mode 1 sector holds {USER} data bytes, not {len(data)}")
    sector = _head(lba, MODE1)
    sector[DATA_AT:MODE1_EDC_AT] = data
    sector[MODE1_EDC_AT : MODE1_EDC_AT + EDC_BYTES] = edc(bytes(sector[:MODE1_EDC_AT]))
    restore_ecc(sector)
    return bytes(sector)


def write_mode2(lba: int, subheader: bytes, data: bytes) -> bytes:
    """A Mode 2 sector. Bit 5 of the submode picks form 2 with 2324 data bytes, else form 1 with 2048."""
    if len(subheader) != SUBHEADER:
        raise SectorError(f"a subheader holds {SUBHEADER} bytes, not {len(subheader)}")
    is_form2 = bool(subheader[SUBMODE] & FORM2_BIT)
    size = FORM2_USER if is_form2 else USER
    if len(data) != size:
        raise SectorError(f"this sector holds {size} data bytes, not {len(data)}")
    sector = _head(lba, MODE2)
    end = XA_DATA_AT + size
    sector[DATA_AT:XA_DATA_AT] = subheader * 2
    sector[XA_DATA_AT:end] = data
    sector[end : end + EDC_BYTES] = edc(bytes(sector[DATA_AT:end]))
    if not is_form2:
        restore_ecc(sector)
    return bytes(sector)


def _expected(sector: bytes, lba: int) -> bytes:
    """The sector the writer makes from the data of this one."""
    mode = sector[MODE_AT]
    if mode == MODE1:
        return write_mode1(lba, sector[DATA_AT:MODE1_EDC_AT])
    if mode != MODE2:
        raise SectorError(f"sector {lba} has mode {mode}")
    subheader = sector[DATA_AT : DATA_AT + SUBHEADER]
    size = FORM2_USER if subheader[SUBMODE] & FORM2_BIT else USER
    out = write_mode2(lba, subheader, sector[XA_DATA_AT : XA_DATA_AT + size])
    # Form 2 may leave its error detection code out.
    is_unchecked = size == FORM2_USER and sector[FORM2_EDC_AT:] == bytes(EDC_BYTES)
    return out[:FORM2_EDC_AT] + bytes(EDC_BYTES) if is_unchecked else out


FIELDS = (
    ("sync", 0, ADDRESS_AT),
    ("address", ADDRESS_AT, MODE_AT),
    ("subheader copy", DATA_AT + SUBHEADER, XA_DATA_AT),
    ("check codes", XA_DATA_AT, SECTOR),
)


def check(sector: bytes, lba: int) -> None:
    """Refuse a sector whose sync, address, mode, subheader copy or check codes are wrong."""
    if len(sector) != SECTOR:
        raise SectorError(f"sector {lba} has {len(sector)} bytes")
    expected = _expected(sector, lba)
    for name, start, end in FIELDS:
        if sector[start:end] != expected[start:end]:
            raise SectorError(f"sector {lba} has a wrong {name}")


def write_image(data: bytes, *, mode: int, ends: Collection[int], tail: int) -> Iterator[bytes]:
    """The raw sectors of a volume of plain data blocks, one at a time.

    Args:
        data: The 2048 byte blocks of the volume.
        mode: 1, or 2 for CD-ROM XA form 1.
        ends: The blocks a Mode 2 subheader marks as the last of a file or folder.
        tail: The first block of the tail, from which a Mode 2 subheader is zero.
    """
    if len(data) % USER or mode not in (MODE1, MODE2):
        raise SectorError("a volume holds whole 2048 byte blocks and takes mode 1 or 2")
    for lba in range(len(data) // USER):
        block = data[lba * USER : (lba + 1) * USER]
        if mode == MODE1:
            yield write_mode1(lba, block)
            continue
        submode = LAST_SUBMODE if lba in ends else PLAIN_SUBMODE
        subheader = bytes(SUBHEADER) if lba >= tail else bytes((0, 0, submode, 0))
        yield write_mode2(lba, subheader, block)
