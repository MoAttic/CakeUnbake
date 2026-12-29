"""What the compiled code of every ROM does at the bytes of a slot.

Each version's dump is read at its hash, and its functions are found through `versions/<v>/symbols.tsv` and
`units.tsv`. Two things are looked for: a load, store or address immediate at the slot's offset in the functions that
can hold the struct, and an absolute address inside the slot of a named object, in any code of the ROM.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass

from cakeunbake.binary import mips
from cakeunbake.guard.layout import Unproven
from cakeunbake.phase1.model import Symbol, read_symbols, read_units
from cakeunbake.project import Project, ProjectError, Segment, Version

_WIDTHS = {
    **dict.fromkeys((0x20, 0x24, 0x28), 1),
    **dict.fromkeys((0x21, 0x25, 0x29), 2),
    **dict.fromkeys((0x22, 0x23, 0x26, 0x27, 0x2A, 0x2B, 0x2E, 0x30, 0x31, 0x38, 0x39), 4),
    **dict.fromkeys((0x1A, 0x1B, 0x2C, 0x2D, 0x35, 0x37, 0x3D, 0x3F), 8),
}
_WRITES_TARGET = frozenset({*range(0x08, 0x0F), 0x18, 0x19, 0x1A, 0x1B, *range(0x20, 0x28), 0x30, 0x37, 0x38, 0x3C})
"""The opcodes that write the general register in the `rt` field: immediates, loads and store conditionals."""
_ADDIU, _ORI, _LUI, _DADDIU = 0x09, 0x0D, 0x0F, 0x19
_NOT_A_STRUCT_BASE = frozenset({0, 28, 29})
"""`$zero`, `$gp` and `$sp`: an immediate on one of these is a constant, a global or a stack slot."""


@dataclass(frozen=True)
class _Image:
    version: Version
    data: bytes
    functions: dict[str, list[tuple[Symbol, Segment]]]
    objects: dict[str, list[Symbol]]


class Roms:
    """The dumps of a project, each read once."""

    def __init__(self, project: Project) -> None:
        self._project = project
        self._images: list[_Image] | str | None = None
        self._immediates: dict[tuple[str, str], frozenset[tuple[int, int]]] = {}
        self._formed: dict[str, frozenset[tuple[int, int]]] = {}

    def _load(self) -> list[_Image]:
        if self._images is None:
            try:
                self._images = [self._image(v) for v in self._project.versions]
            except (Unproven, ProjectError, OSError) as error:
                self._images = str(error)
        if isinstance(self._images, str):
            raise Unproven(self._images)
        return self._images

    def _image(self, version: Version) -> _Image:
        if version.program or version.packed or not any(s.code for s in version.segments):
            raise Unproven(f"{version.name}: not every code byte of the version can be read from its dump")
        if not version.dump.is_file():
            raise Unproven(f"{version.name}: the dump is not here, so no ROM can be checked")
        data = version.dump.read_bytes()
        if version.hash and hashlib.sha1(data, usedforsecurity=False).hexdigest() != version.hash:
            raise Unproven(f"{version.name}: the dump does not have its hash")
        folder = self._project.version_dir(version.name)
        units = [u for u in read_units(folder) if u.kind == "code"]
        segments = {s.name: s for s in version.segments if s.code}
        functions: dict[str, list[tuple[Symbol, Segment]]] = {}
        objects: dict[str, list[Symbol]] = {}
        for symbol in read_symbols(folder):
            if symbol.kind != "func":
                objects.setdefault(symbol.name, []).append(symbol)
                continue
            region = next((u.region for u in units if u.path == symbol.unit and u.holds(symbol.address)), "")
            if region in segments:
                functions.setdefault(symbol.name, []).append((symbol, segments[region]))
        return _Image(version, data, functions, objects)

    def versions_holding(self, name: str) -> tuple[int, int]:
        """How many versions hold code for a function of this name, and how many versions there are."""
        images = self._load()
        return sum(name in image.functions for image in images), len(images)

    def check_offset(self, names: set[str], offset: int, size: int) -> None:
        """Refuse when one of these functions, in any version, has an immediate at the slot's offset."""
        for image in self._load():
            for name in sorted(names & image.functions.keys()):
                if any(
                    (immediate + i - offset) & 0xFFFF < size
                    for immediate, width in self._accesses(image, name)
                    for i in range(width)
                ):
                    raise Unproven(f"{image.version.name}: {name} has an access at offset 0x{offset:x}")

    def _accesses(self, image: _Image, name: str) -> frozenset[tuple[int, int]]:
        """The immediate and width of each load, store and address of a function on a register that may point."""
        key = (image.version.name, name)
        if key not in self._immediates:
            found = set()
            for symbol, segment in image.functions[name]:
                at = symbol.address - segment.vram + segment.rom
                for word in mips.words(image.data[at : at + symbol.size], little=False):
                    op, base = word >> 26, (word >> 21) & 31
                    width = 1 if op in (_ADDIU, _DADDIU, _ORI) else _WIDTHS.get(op, 0)
                    if width and base not in _NOT_A_STRUCT_BASE:
                        found.add((word & 0xFFFF, width))
            self._immediates[key] = frozenset(found)
        return self._immediates[key]

    def check_object(self, name: str, offset: int, size: int, stride: int) -> None:
        """Refuse when code of a ROM forms an address inside the slot of this object, or the object is not mapped."""
        for image in self._load():
            symbols = image.objects.get(name, [])
            if not symbols:
                raise Unproven(f"{image.version.name}: {name} has no symbol, so its address is not known")
            for symbol in symbols:
                if symbol.size % stride:
                    raise Unproven(f"{image.version.name}: the size of {name} does not fit the layout of its type")
                if image.version.name not in self._formed:
                    self._formed[image.version.name] = frozenset(_addresses(image))
                for address, width in self._formed[image.version.name]:
                    at = address - symbol.address
                    if -width < at < symbol.size and any(
                        0 <= at + i < symbol.size and (at + i) % stride - offset in range(size) for i in range(width)
                    ):
                        raise Unproven(f"{image.version.name}: code forms an address in the slot of {name}")


def _addresses(image: _Image) -> Iterator[tuple[int, int]]:
    """Each absolute address that a `lui` and a later immediate form in the code, with the bytes it reaches."""
    for segment in image.version.segments:
        if not segment.code:
            continue
        high: dict[int, int] = {}
        for word in mips.words(image.data[segment.rom : segment.end], little=False):
            op, base, target = word >> 26, (word >> 21) & 31, (word >> 16) & 31
            immediate = word & 0xFFFF
            signed = immediate - 0x10000 if immediate & 0x8000 else immediate
            if op == _LUI:
                high[target] = immediate << 16
                continue
            if op == 0:  # An index added to a high half keeps it.
                other, result = target, (word >> 11) & 31
                kept = high.get(base, high.get(other))
                high.pop(result, None)
                if kept is not None and word & 0x3F in (0x20, 0x21, 0x2D):
                    high[result] = kept
                continue
            forms = op in (_ADDIU, _DADDIU, _ORI)
            width = 1 if forms else _WIDTHS.get(op, 0)
            address = None
            if width and base in high:
                address = (high[base] | immediate) if op == _ORI else (high[base] + signed) & 0xFFFFFFFF
                yield address, width
            if op in _WRITES_TARGET:
                high.pop(target, None)
                if forms and address is not None:
                    high[target] = address
