"""What the compiled code of every ROM does at the bytes of a slot.

Each version's dump is unpacked by its console plugin and refused unless the program has its hash of record. Its
functions are found through `versions/<v>/symbols.tsv` and `units.tsv` in the code regions of that program. Two
things are looked for: a load, store or address immediate at the slot's offset in the functions that can hold the
struct, and an address inside the slot of a named object, absolute or `$gp` relative, in any code of the ROM.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cakeunbake import plugin
from cakeunbake.binary import mips
from cakeunbake.guard.layout import Unproven
from cakeunbake.phase1.model import Symbol, read_symbols, read_units
from cakeunbake.plugin import ConsolePlugin, PluginError
from cakeunbake.project import Project, ProjectError, Version

if TYPE_CHECKING:
    from cakeunbake.program import Program, Region

_WIDTHS = {
    **dict.fromkeys((0x20, 0x24, 0x28), 1),
    **dict.fromkeys((0x21, 0x25, 0x29), 2),
    **dict.fromkeys((0x22, 0x23, 0x26, 0x27, 0x2A, 0x2B, 0x2E, 0x30, 0x31, 0x38, 0x39), 4),
    **dict.fromkeys((0x1A, 0x1B, 0x2C, 0x2D, 0x35, 0x37, 0x3D, 0x3F), 8),
}
_QUAD_WIDTHS = dict.fromkeys((0x1E, 0x1F, 0x36, 0x3E), 16)
"""The 16 byte loads and stores of a processor with 128 bit registers: `lq`, `sq`, `lqc2` and `sqc2`."""
_WRITES_TARGET = frozenset(
    {*range(0x08, 0x0F), 0x18, 0x19, 0x1A, 0x1B, 0x1E, *range(0x20, 0x28), 0x30, 0x37, 0x38, 0x3C}
)
"""The opcodes that write the general register in the `rt` field: immediates, loads and store conditionals."""
_ADDIU, _ORI, _LUI, _DADDIU = 0x09, 0x0D, 0x0F, 0x19
_GP = 28
_QUAD_REGISTER_BITS = 128
_NOT_A_STRUCT_BASE = frozenset({0, _GP, 29})
"""`$zero`, `$gp` and `$sp`: an immediate on one of these is a constant, a global or a stack slot."""
_REGINFO_GP = 20
"""Where `ri_gp_value` stands in the `.reginfo` record of a MIPS ELF."""


@dataclass(frozen=True)
class _Image:
    version: Version
    program: Program
    widths: dict[int, int]
    gp: int | None
    functions: dict[str, list[tuple[Symbol, Region]]]
    objects: dict[str, list[Symbol]]

    def words(self, at: int, size: int) -> list[int]:
        """The instructions in `size` bytes of the program from `at`."""
        return mips.words(self.program.data[at : at + size], self.program.little)


class Roms:
    """The dumps of a project, each read once."""

    def __init__(self, project: Project) -> None:
        self._project = project
        self._console: ConsolePlugin | None = None
        self._images: list[_Image] | str | None = None
        self._immediates: dict[tuple[str, str], frozenset[tuple[int, int]]] = {}
        self._formed: dict[str, frozenset[tuple[int, int]]] = {}

    def console(self) -> ConsolePlugin:
        """The console plugin of the project, or a refusal when it cannot be loaded."""
        if self._console is None:
            try:
                self._console = plugin.load(self._project.console)
            except PluginError as error:
                raise Unproven(str(error)) from error
        return self._console

    def _load(self) -> list[_Image]:
        if self._images is None:
            try:
                self._images = [self._image(v) for v in self._project.versions]
            except (Unproven, ProjectError, PluginError, OSError) as error:
                self._images = str(error)
        if isinstance(self._images, str):
            raise Unproven(self._images)
        return self._images

    def _image(self, version: Version) -> _Image:
        console = self.console()
        if not version.hash:
            raise Unproven(f"{version.name}: the version has no hash, so its dump cannot be checked")
        if not version.dump.is_file():
            raise Unproven(f"{version.name}: the dump is not here, so no ROM can be checked")
        program = console.unpack(version.dump.read_bytes(), version)
        if console.digest(program.data) != version.hash:
            raise Unproven(f"{version.name}: the dump does not have its hash")
        code = program.code_regions()
        if not code or program.packed or any(r.code and r.nobits for r in program.regions):
            raise Unproven(f"{version.name}: not every code byte of the version can be read from its dump")
        functions, objects = self._map(version, code)
        widths = _WIDTHS | _QUAD_WIDTHS if console.abi.register_bits == _QUAD_REGISTER_BITS else _WIDTHS
        return _Image(version, program, widths, _gp(program), functions, objects)

    def _map(
        self, version: Version, code: list[Region]
    ) -> tuple[dict[str, list[tuple[Symbol, Region]]], dict[str, list[Symbol]]]:
        """The functions of a version, each with the code region that holds it, and its other symbols."""
        folder = self._project.version_dir(version.name)
        units = [u for u in read_units(folder) if u.kind == "code"]
        functions: dict[str, list[tuple[Symbol, Region]]] = {}
        objects: dict[str, list[Symbol]] = {}
        for symbol in read_symbols(folder):
            if symbol.kind != "func":
                objects.setdefault(symbol.name, []).append(symbol)
                continue
            unit = next((u for u in units if u.path == symbol.unit and u.holds(symbol.address)), None)
            if unit is None:
                continue
            if not symbol.size:
                raise Unproven(f"{version.name}: {symbol.name} has no size, so its code is not known")
            end = symbol.address + symbol.size
            region = next((r for r in code if r.name == unit.region and r.holds(symbol.address) and end <= r.end), None)
            if region is None:
                raise Unproven(f"{version.name}: the code of {symbol.name} is not in the region {unit.region}")
            functions.setdefault(symbol.name, []).append((symbol, region))
        return functions, objects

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
            for symbol, region in image.functions[name]:
                for word in image.words(region.offset + symbol.address - region.vaddr, symbol.size):
                    op, base = word >> 26, (word >> 21) & 31
                    width = 1 if op in (_ADDIU, _DADDIU, _ORI) else image.widths.get(op, 0)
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


def _gp(program: Program) -> int | None:
    """The `$gp` value the program names, or None when it names none."""
    section = program.elf.section(".reginfo") if program.elf else None
    if program.elf is None or section is None:
        return None
    order = "<I" if program.little else ">I"
    return struct.unpack_from(order, program.elf.section_bytes(section), _REGINFO_GP)[0] or None


def _held(image: _Image, high: dict[int, int], register: int) -> int | None:
    """What a register is known to hold. `$gp` of an ELF program keeps its one value through all of the code."""
    if register != _GP or image.program.elf is None:
        return high.get(register)
    if image.gp is None:
        raise Unproven(f"{image.version.name}: code reaches memory through $gp and the program names no $gp value")
    return image.gp


def _addresses(image: _Image) -> Iterator[tuple[int, int]]:
    """Each address that a `lui` or `$gp` and a later immediate form in the code, with the bytes it reaches."""
    for region in image.program.code_regions():
        high: dict[int, int] = {}
        for word in image.words(region.offset, region.size):
            formed = _step(image, high, word)
            if formed:
                yield formed


def _step(image: _Image, high: dict[int, int], word: int) -> tuple[int, int] | None:
    """Follow one instruction: keep what the registers hold, and give the address it forms or reaches."""
    op, base, target = word >> 26, (word >> 21) & 31, (word >> 16) & 31
    immediate = word & 0xFFFF
    if op == _LUI:
        high[target] = immediate << 16
        return None
    if op == 0:
        _keep_index(image, high, word, base, target)
        return None
    forms = op in (_ADDIU, _DADDIU, _ORI)
    width = 1 if forms else image.widths.get(op, 0)
    held = _held(image, high, base) if width else None
    address = None
    if held is not None:
        signed = immediate - 0x10000 if immediate & 0x8000 else immediate
        address = (held | immediate) if op == _ORI else (held + signed) & 0xFFFFFFFF
    if op in _WRITES_TARGET:
        high.pop(target, None)
        if forms and address is not None:
            high[target] = address
    return None if address is None else (address, width)


def _keep_index(image: _Image, high: dict[int, int], word: int, base: int, other: int) -> None:
    """A register operation: an index added to a high half keeps it, and any other result is not known."""
    result = (word >> 11) & 31
    kept = None
    if word & 0x3F in (0x20, 0x21, 0x2D):
        kept = _held(image, high, base)
        if kept is None:
            kept = _held(image, high, other)
    high.pop(result, None)
    if kept is not None:
        high[result] = kept
