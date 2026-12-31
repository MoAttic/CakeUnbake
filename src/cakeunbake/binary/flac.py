"""Bare FLAC frames of 16 bit stereo, as CHD stores them: no stream header, and the count of samples known.

The check codes of a frame are not read, because CHD checks the CRC of the hunk that holds it.
"""

from __future__ import annotations

import struct

from cakeunbake.binary.huffman import BitReader

SYNC_CODE = 0x3FFE
SYNC_BITS = 14
SAMPLE_BITS = 16
CHANNELS = 2
FIXED_WEIGHTS: tuple[tuple[int, ...], ...] = ((), (1,), (2, -1), (3, -3, 1), (4, -6, 4, -1))
BLOCK_SIZES = {1: 192, **{code: 576 << (code - 2) for code in range(2, 6)}}
BLOCK_SIZES.update({code: 256 << (code - 8) for code in range(8, 16)})
BLOCK_BYTE, BLOCK_WORD = 6, 7
RATE_BYTE, RATE_WORD, RATE_TENS, RATE_INVALID = 12, 13, 14, 15
INDEPENDENT_STEREO, LEFT_SIDE, SIDE_RIGHT, MID_SIDE = 1, 8, 9, 10
CONSTANT, VERBATIM, FIRST_FIXED, LAST_FIXED, FIRST_LPC = 0, 1, 8, 12, 32
BYTE = 8
BYTE_MASK = 0xFF
CODE_BITS, TYPE_BITS, SIZE_BITS = 4, 6, 3
PARTITION_BITS, RAW_BITS, PRECISION_BITS, SHIFT_BITS = 4, 5, 4, 5
UTF8_FOLLOW = 6


class FlacError(ValueError):
    """Bytes that are no FLAC frame of 16 bit stereo."""


def _skip_number(reader: BitReader) -> None:
    """The frame or sample number, stored like a UTF-8 character."""
    first = reader.take(BYTE)
    ones = BYTE - (first ^ BYTE_MASK).bit_length()
    for _ in range(max(ones - 1, 0)):
        if reader.take(BYTE) >> UTF8_FOLLOW != CHANNELS:
            raise FlacError("a broken frame number")


def _frame_header(reader: BitReader) -> tuple[int, int]:
    """The count of samples and the channel assignment of the next frame."""
    if reader.take(SYNC_BITS) != SYNC_CODE:
        raise FlacError("no frame starts here")
    reader.take(2)
    block_code, rate_code = reader.take(CODE_BITS), reader.take(CODE_BITS)
    assignment, size_code = reader.take(CODE_BITS), reader.take(SIZE_BITS)
    reader.take(1)
    _skip_number(reader)
    if block_code in (BLOCK_BYTE, BLOCK_WORD):
        block = reader.take(BYTE if block_code == BLOCK_BYTE else SAMPLE_BITS) + 1
    elif block_code in BLOCK_SIZES:
        block = BLOCK_SIZES[block_code]
    else:
        raise FlacError("a reserved block size")
    if rate_code == RATE_INVALID:
        raise FlacError("a reserved sample rate")
    if rate_code in (RATE_BYTE, RATE_WORD, RATE_TENS):
        reader.take(BYTE if rate_code == RATE_BYTE else SAMPLE_BITS)
    if size_code not in (0, CODE_BITS):
        raise FlacError("the samples are not of 16 bits")
    reader.take(BYTE)
    return block, assignment


def _residual(reader: BitReader, block: int, order: int) -> list[int]:
    """The Rice coded differences from the prediction."""
    method = reader.take(2)
    if method > 1:
        raise FlacError("a reserved residual method")
    width = PARTITION_BITS + method
    escape = (1 << width) - 1
    partitions = reader.take(PARTITION_BITS)
    out: list[int] = []
    for index in range(1 << partitions):
        count = (block >> partitions) - (0 if index else order)
        parameter = reader.take(width)
        if parameter == escape:
            raw = reader.take(RAW_BITS)
            out += [reader.signed(raw) for _ in range(count)]
            continue
        for _ in range(count):
            value = (reader.zeros() << parameter) | reader.take(parameter)
            out.append((value >> 1) ^ -(value & 1))
    return out


def _predict(samples: list[int], residual: list[int], weights: tuple[int, ...] | list[int], shift: int) -> list[int]:
    """Warm up samples carried on by a linear predictor, newest sample first in the weights."""
    order = len(weights)
    for difference in residual:
        past = samples[len(samples) - order :]
        total = sum(weight * sample for weight, sample in zip(weights, reversed(past), strict=True))
        samples.append(difference + (total >> shift))
    return samples


def _lpc(reader: BitReader, block: int, order: int, bits: int) -> list[int]:
    warm = [reader.signed(bits) for _ in range(order)]
    precision = reader.take(PRECISION_BITS) + 1
    shift = reader.signed(SHIFT_BITS)
    if shift < 0:
        raise FlacError("a negative predictor shift")
    weights = [reader.signed(precision) for _ in range(order)]
    return _predict(warm, _residual(reader, block, order), weights, shift)


def _samples(reader: BitReader, kind: int, block: int, bits: int) -> list[int]:
    if kind == CONSTANT:
        return [reader.signed(bits)] * block
    if kind == VERBATIM:
        return [reader.signed(bits) for _ in range(block)]
    if FIRST_FIXED <= kind <= LAST_FIXED:
        order = kind - FIRST_FIXED
        warm = [reader.signed(bits) for _ in range(order)]
        return _predict(warm, _residual(reader, block, order), FIXED_WEIGHTS[order], 0)
    if kind >= FIRST_LPC:
        return _lpc(reader, block, kind - FIRST_LPC + 1, bits)
    raise FlacError("a reserved subframe type")


def _subframe(reader: BitReader, block: int, bits: int) -> list[int]:
    """One channel of one frame."""
    if reader.take(1):
        raise FlacError("a broken subframe header")
    kind = reader.take(TYPE_BITS)
    wasted = reader.zeros() + 1 if reader.take(1) else 0
    out = _samples(reader, kind, block, bits - wasted)
    return [sample << wasted for sample in out] if wasted else out


def _join(assignment: int, first: list[int], second: list[int]) -> tuple[list[int], list[int]]:
    """Left and right from the two stored channels."""
    if assignment == LEFT_SIDE:
        return first, [a - b for a, b in zip(first, second, strict=True)]
    if assignment == SIDE_RIGHT:
        return [a + b for a, b in zip(first, second, strict=True)], second
    if assignment == MID_SIDE:
        middle = [(a << 1) | (b & 1) for a, b in zip(first, second, strict=True)]
        left = [(m + b) >> 1 for m, b in zip(middle, second, strict=True)]
        return left, [(m - b) >> 1 for m, b in zip(middle, second, strict=True)]
    return first, second


def _frame(reader: BitReader) -> list[int]:
    """The samples of the next frame, left and right in turns."""
    block, assignment = _frame_header(reader)
    if assignment not in (INDEPENDENT_STEREO, LEFT_SIDE, SIDE_RIGHT, MID_SIDE):
        raise FlacError("the frame is not stereo")
    side_first = assignment == SIDE_RIGHT
    side_second = assignment in (LEFT_SIDE, MID_SIDE)
    first = _subframe(reader, block, SAMPLE_BITS + side_first)
    second = _subframe(reader, block, SAMPLE_BITS + side_second)
    reader.align()
    reader.take(SAMPLE_BITS)
    reader.check()
    out = [0] * (block * CHANNELS)
    out[0::2], out[1::2] = _join(assignment, first, second)
    return out


def decode(data: bytes, pairs: int, byte_order: str) -> tuple[bytes, int]:
    """`pairs` stereo samples as bytes of the byte order `<` or `>`, and the count of input bytes they took."""
    reader = BitReader(data)
    out: list[int] = []
    while len(out) < pairs * CHANNELS:
        out += _frame(reader)
    if len(out) != pairs * CHANNELS:
        raise FlacError("the frames hold more samples than the block")
    return struct.pack(f"{byte_order}{len(out)}h", *out), reader.position // BYTE
