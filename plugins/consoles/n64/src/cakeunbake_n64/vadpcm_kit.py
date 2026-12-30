"""VADPCM as the encoder of the console kit writes it, for samples that no frame need rebuild exactly.

The kit quantises: the predictor whose errors have the least energy, the shift that brings the largest error into a
nibble, and one more shift when a nibble still overflows. `encode` takes a frame that needs no shift as it is. For any
other it prefers the frame `vadpcm.fit_frame` finds, which rebuilds the samples exactly.

A game encoded a recording, and a few frames of it decode to samples that another frame also rebuilds. `recording`
gives samples that encode to exactly the frames at hand: the decoded ones, and for such a frame the nearest ones that
quantise to its nibbles and make the encoder choose its predictor and shift.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from cakeunbake_n64.vadpcm import (
    FRAME,
    HALF,
    HIGH,
    LOW,
    NIBBLE_BITS,
    NIBBLE_HIGH,
    NIBBLE_LOW,
    NIBBLE_MASK,
    SAMPLES,
    SHIFTS,
    Book,
    VadpcmError,
    check_book,
    clamp,
    decode_frame,
    fit_frame,
    nibbles_of,
    pack_frame,
    predict,
)

STARTS = 200  # the starting points a search for a recording may take
CHOICES = 16  # the values of one sample that search looks at
# The linear congruential generator that draws the next starting point, so every run searches the same way.
DRAW_FACTOR, DRAW_STEP, DRAW_MASK, DRAW_SHIFT = 1103515245, 12345, 0x7FFFFFFF, 12

type Distance = tuple[int, int, int]
EXACT: Distance = (0, 0, 0)


def _errors(samples: Sequence[int], weights: Sequence[int], older: int, newer: int) -> list[int]:
    """What each sample differs from its prediction when the earlier errors are kept whole."""
    out: list[int] = []
    for half in (0, HALF):
        errors: list[int] = []
        for sample in samples[half : half + HALF]:
            errors.append(sample - predict(weights, older, newer, errors))
        out += errors
        older, newer = samples[half + HALF - 2], samples[half + HALF - 1]
    return out


def _round(error: int, shift: int) -> int:
    """An error in steps of the shift. Half a step rounds toward zero."""
    if not shift:
        return error
    steps = (2 * abs(error) + (1 << shift) - 1) >> (shift + 1)
    return steps if error > 0 else -steps


def _steps(
    samples: Sequence[int], weights: Sequence[int], shift: int, older: int, newer: int
) -> tuple[list[int], bool]:
    """The nibbles of 16 samples at a shift, and whether one lies more than a step outside a nibble."""
    out: list[int] = []
    overflow = False
    for half in (0, HALF):
        residuals: list[int] = []
        rebuilt: list[int] = []
        for sample in samples[half : half + HALF]:
            value = predict(weights, older, newer, residuals)
            steps = _round(sample - value, shift)
            nibble = max(NIBBLE_LOW, min(NIBBLE_HIGH, steps))
            overflow |= abs(nibble - steps) > 1
            out.append(nibble)
            residuals.append(nibble << shift)
            rebuilt.append(value + residuals[-1])
        older, newer = rebuilt[-2:]
    return out, overflow


def _quantise(samples: Sequence[int], book: Book, older: int, newer: int) -> bytes:
    """The frame the encoder of the console kit writes for 16 samples."""
    errors = [_errors(samples, weights, older, newer) for weights in book]
    predictor = min(range(len(book)), key=lambda k: sum(error * error for error in errors[k]))
    peak = max((clamp(error) for error in errors[predictor]), key=abs)
    shift = 0
    while shift < SHIFTS - 1 and not NIBBLE_LOW <= peak <= NIBBLE_HIGH:
        peak = -(-peak >> 1) if peak < 0 else peak >> 1
        shift += 1
    nibbles, overflow = _steps(samples, book[predictor], shift, older, newer)
    if overflow:
        shift = min(shift + 1, SHIFTS - 1)
        nibbles, _ = _steps(samples, book[predictor], shift, older, newer)
    return pack_frame(shift, predictor, nibbles)


def encode_frame(samples: Sequence[int], book: Book, older: int, newer: int) -> bytes:
    """The frame of 16 samples that follow the decoded samples `older` and `newer`."""
    kit = _quantise(samples, book, older, newer)
    return kit if not kit[0] >> NIBBLE_BITS else fit_frame(samples, book, older, newer) or kit


def encode(samples: Sequence[int], book: Book) -> bytes:
    """The frames of `samples`. Samples that a decoder can produce with this book come back from them unchanged."""
    check_book(book)
    if len(samples) % SAMPLES:
        raise VadpcmError("the samples are not whole frames")
    out = bytearray()
    older = newer = 0
    for at in range(0, len(samples), SAMPLES):
        frame = encode_frame(samples[at : at + SAMPLES], book, older, newer)
        out += frame
        older, newer = decode_frame(frame, book, older, newer)[-2:]
    return bytes(out)


def _neighbours(nibble: int) -> set[int]:
    """The steps that quantise to a nibble. The two ends of a nibble also take the step beyond them."""
    out = {nibble}
    if nibble == NIBBLE_LOW:
        out.add(nibble - 1)
    if nibble == NIBBLE_HIGH:
        out.add(nibble + 1)
    return out


def _values(frame: bytes, book: Book, older: int, newer: int) -> list[list[int]]:
    """For each sample of a frame the values that quantise to its nibble, the decoded value first."""
    shift, weights = frame[0] >> NIBBLE_BITS, book[frame[0] & NIBBLE_MASK]
    nibbles = nibbles_of(frame)
    out = []
    for half in (0, HALF):
        residuals: list[int] = []
        rebuilt: list[int] = []
        for nibble in nibbles[half : half + HALF]:
            value = predict(weights, older, newer, residuals)
            residuals.append(nibble << shift)
            rebuilt.append(value + residuals[-1])
            center = clamp(rebuilt[-1])
            steps = _neighbours(nibble)
            reach = (1 << shift >> 1) + (1 << shift) * (len(steps) - 1)
            near = range(max(LOW, center - reach), min(HIGH, center + reach) + 1)
            found = [sample for sample in near if _round(sample - value, shift) in steps]
            found = found[:: max(1, len(found) // CHOICES)] + found[-1:]
            out.append(sorted({center, *found}, key=lambda sample: (abs(sample - center), sample)))
        older, newer = rebuilt[-2:]
    return out


@dataclass(frozen=True)
class _Target:
    """The frame a recording must encode to, and the decoded samples that stand before it."""

    frame: bytes
    book: Book
    older: int
    newer: int

    def distance(self, samples: list[int], start: int) -> Distance:
        """How far the encoder is from writing the frame for these samples. `EXACT` is the frame itself."""
        older, newer = self.older, self.newer
        found = _quantise(samples, self.book, older, newer)
        if found == self.frame:
            return 0, 0, int(encode_frame(samples, self.book, older, newer) != self.frame)
        shift, predictor = self.frame[0] >> NIBBLE_BITS, self.frame[0] & NIBBLE_MASK
        excess = 0
        if found[0] & NIBBLE_MASK != predictor:
            energies = [sum(error * error for error in _errors(samples, w, older, newer)) for w in self.book]
            excess = 1 + energies[predictor] - min(energies)
        # A shift is taken only when the largest error does not fit the shift below it.
        peak = max(abs(error) for error in _errors(samples, self.book[predictor], older, newer))
        short = max(0, ((NIBBLE_HIGH + 1) << shift >> 1) - peak)
        # Every other starting point closes the gap to the shift before the gap to the predictor.
        return (1 + short, excess, 1) if start % 2 else (excess, 1 + short, 1)


def _nearest(
    target: _Target, samples: list[int], at: int, choices: list[int], start: int
) -> tuple[list[int], Distance]:
    """The samples with the one at `at` changed to the choice that brings them nearest the frame."""
    best = target.distance(samples, start)
    for choice in choices:
        trial = [*samples[:at], choice, *samples[at + 1 :]]
        found = target.distance(trial, start)
        if found < best:
            best, samples = found, trial
    return samples, best


def _climb(target: _Target, values: list[list[int]], samples: list[int], start: int) -> list[int] | None:
    """Change one sample at a time while that comes nearer the frame. None when it stops short of it."""
    best = target.distance(samples, start)
    moved = True
    while moved and best != EXACT:
        before = best
        for at, choices in enumerate(values):
            samples, best = _nearest(target, samples, at, choices, start)
        moved = best < before
    return samples if best == EXACT else None


def _recorded(target: _Target) -> list[int] | None:
    """Samples near the decoded ones that the encoder turns into the frame, or None when the search finds none."""
    values = _values(target.frame, target.book, target.older, target.newer)
    seed = 1
    samples = [choices[0] for choices in values]
    for start in range(STARTS):
        found = _climb(target, values, samples, start)
        if found is not None:
            return found
        samples = []
        for choices in values:
            seed = (seed * DRAW_FACTOR + DRAW_STEP) & DRAW_MASK
            samples.append(choices[(seed >> DRAW_SHIFT) % len(choices)])
    return None


def recording(data: bytes, book: Book) -> list[int]:
    """The samples of `data` that `encode` turns back into `data`.

    A frame with none found keeps its decoded samples, and those encode to another frame that sounds the same.
    """
    check_book(book)
    if len(data) % FRAME:
        raise VadpcmError("the data is not whole frames")
    out: list[int] = []
    older = newer = 0
    for at in range(0, len(data), FRAME):
        frame = data[at : at + FRAME]
        samples = decoded = decode_frame(frame, book, older, newer)
        if encode_frame(decoded, book, older, newer) != frame:
            samples = _recorded(_Target(frame, book, older, newer)) or decoded
        out += samples
        older, newer = decoded[-2:]
    return out
