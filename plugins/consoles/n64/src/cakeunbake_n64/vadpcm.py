"""N64 libultra VADPCM of order 2: decode frames to PCM, and encode PCM and its codebook back to frames.

A frame is 9 bytes: a byte of shift and predictor, then 16 signed nibbles, high one first. It decodes to 16 samples in
two halves of 8. A book holds, for each predictor, 8 weights of the second last sample and then 8 of the last one.

The encoder is given no frame headers. For every predictor it searches the nibbles that rebuild the samples, at each
shift. A clamped sample leaves its residual open, so there the search tries each nibble that reaches the limit. More
than one choice can rebuild the same samples, so it then chooses as the game banks do: the widest shift for each
predictor, then the predictor with the least residual energy in steps of its shift, and shift 0 for a frame of zero
nibbles.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

FRAME, SAMPLES, HALF, SHIFTS = 9, 16, 8, 13
LOW, HIGH = -32768, 32767
NIBBLE_BITS, NIBBLE_MASK = 4, 15
NIBBLE_LOW, NIBBLE_HIGH = -8, 7
PREDICTORS = 16
FRACTION_BITS = 11  # the weights of a book are fixed point numbers with this many bits below the point
TRIES = 4096  # the nibbles one half may try before its shift is given up

Book = Sequence[Sequence[int]]


class VadpcmError(ValueError):
    """Frames, samples or a book that the format cannot hold."""


def check_book(book: Book) -> None:
    """Refuse a book with no predictor, too many of them or a predictor of another order."""
    if not 1 <= len(book) <= PREDICTORS or any(len(weights) != 2 * HALF for weights in book):
        raise VadpcmError("a book holds 1 to 16 predictors of 16 weights each")


def clamp(value: int) -> int:
    """A sample held to 16 bits."""
    return max(LOW, min(HIGH, value))


def predict(weights: Sequence[int], older: int, newer: int, residuals: Sequence[int]) -> int:
    """The prediction of the next sample of a half, after the residuals its earlier samples took."""
    step = len(residuals)
    total = weights[step] * older + weights[HALF + step] * newer
    for back in range(step):
        total += weights[HALF + step - 1 - back] * residuals[back]
    return total >> FRACTION_BITS


def nibbles_of(frame: bytes) -> list[int]:
    """The 16 signed nibbles of a frame."""
    halves = [nibble for byte in frame[1:] for nibble in (byte >> NIBBLE_BITS, byte & NIBBLE_MASK)]
    return [nibble - (NIBBLE_MASK + 1) if nibble > NIBBLE_HIGH else nibble for nibble in halves]


def pack_frame(shift: int, predictor: int, nibbles: Sequence[int]) -> bytes:
    """The 9 bytes of a frame."""
    pairs = zip(nibbles[::2], nibbles[1::2], strict=True)
    body = ((high & NIBBLE_MASK) << NIBBLE_BITS | low & NIBBLE_MASK for high, low in pairs)
    return bytes([shift << NIBBLE_BITS | predictor, *body])


def decode_frame(frame: bytes, book: Book, older: int, newer: int) -> list[int]:
    """The 16 samples of a frame that follows `older` and `newer`."""
    shift, predictor = frame[0] >> NIBBLE_BITS, frame[0] & NIBBLE_MASK
    if shift >= SHIFTS or predictor >= len(book):
        raise VadpcmError(f"a frame has head {frame[0]:#x}")
    nibbles = nibbles_of(frame)
    out: list[int] = []
    for half in (0, HALF):
        residuals: list[int] = []
        for nibble in nibbles[half : half + HALF]:
            value = predict(book[predictor], older, newer, residuals)
            residuals.append(nibble << shift)
            out.append(clamp(value + residuals[-1]))
        older, newer = out[-2:]
    return out


def decode(data: bytes, book: Book) -> list[int]:
    """16 samples for each frame, clamped to 16 bits as the console clamps them."""
    check_book(book)
    if len(data) % FRAME:
        raise VadpcmError("the data is not whole frames")
    out = [0, 0]
    for at in range(0, len(data), FRAME):
        out += decode_frame(data[at : at + FRAME], book, out[-2], out[-1])
    return out[2:]


def _choices(sample: int, need: int, scale: int) -> range:
    """The nibbles worth trying for a sample that lies `need` from its prediction, the nearest first."""
    # A clamped sample is rebuilt by any residual that reaches the limit.
    if sample == HIGH:
        return range(max(NIBBLE_LOW, -(-need // scale)), NIBBLE_HIGH + 1)
    if sample == LOW:
        return range(min(NIBBLE_HIGH, need // scale), NIBBLE_LOW - 1, -1)
    exact = need // scale
    if need % scale or not NIBBLE_LOW <= exact <= NIBBLE_HIGH:
        return range(0)
    return range(exact, exact + 1)


@dataclass
class _Half:
    """The search for the residuals that rebuild 8 samples at one shift."""

    samples: Sequence[int]
    weights: Sequence[int]
    older: int
    newer: int
    shift: int
    residuals: list[int] = field(default_factory=list)
    tries: int = field(default_factory=lambda: TRIES)

    def energy(self) -> int | None:
        """The energy of the residuals that rebuild the samples left, or None when none do."""
        if len(self.residuals) == HALF:
            return 0
        sample = self.samples[len(self.residuals)]
        need = sample - predict(self.weights, self.older, self.newer, self.residuals)
        for nibble in _choices(sample, need, 1 << self.shift):
            if not self.tries:
                return None
            self.tries -= 1
            self.residuals.append(nibble << self.shift)
            rest = self.energy()
            if rest is not None:
                return rest + need * need
            self.residuals.pop()
        return None


def _widest(samples: Sequence[int], weights: Sequence[int], older: int, newer: int) -> tuple[int, bytes, int] | None:
    """The widest shift at which a predictor rebuilds 16 samples, or None.

    It comes with the packed signed nibbles and the residual energy.
    """
    for shift in range(SHIFTS - 1, -1, -1):
        first = _Half(samples[:HALF], weights, older, newer, shift)
        first_energy = first.energy()
        if first_energy is None:
            continue
        second = _Half(samples[HALF:], weights, samples[HALF - 2], samples[HALF - 1], shift)
        second_energy = second.energy()
        if second_energy is None:
            continue
        nibbles = [residual >> shift for residual in first.residuals + second.residuals]
        return shift, pack_frame(0, 0, nibbles)[1:], first_energy + second_energy
    return None


def fit_frame(samples: Sequence[int], book: Book, older: int, newer: int) -> bytes | None:
    """The frame that rebuilds 16 samples exactly, or None when this book has none."""
    best: tuple[int, int] | None = None
    out = None
    for predictor, weights in enumerate(book):
        found = _widest(samples, weights, older, newer)
        if found is None:
            continue
        shift, body, energy = found
        # The energy in steps of the shift, scaled to steps of the widest shift so predictors compare.
        rank = (energy << 2 * (SHIFTS - 1 - shift), predictor)
        if best is None or rank < best:
            head = (shift if any(body) else 0) << NIBBLE_BITS | predictor
            best, out = rank, bytes([head]) + body
    return out


def encode(samples: Sequence[int], book: Book) -> bytes:
    """The frames of `samples`. Only samples that a decoder can produce with this book encode."""
    check_book(book)
    if len(samples) % SAMPLES:
        raise VadpcmError("the samples are not whole frames")
    out = bytearray()
    older = newer = 0
    for at in range(0, len(samples), SAMPLES):
        frame = fit_frame(samples[at : at + SAMPLES], book, older, newer)
        if frame is None:
            raise VadpcmError(f"no frame of this book rebuilds the samples at {at}")
        out += frame
        older, newer = samples[at + SAMPLES - 2], samples[at + SAMPLES - 1]
    return bytes(out)
