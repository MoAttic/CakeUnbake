"""The PlayStation 2 console plugin: the R5900 EABI, the EE GCC toolchain, the Sony SDK and the report header.

The hash of record is SHA-256.
"""

from __future__ import annotations

import argparse
import re
from typing import Any, ClassVar, override

from cakeunbake.plugin import Abi, ConsolePlugin, Library, PluginError
from cakeunbake.program import Program
from cakeunbake.project import Version
from cakeunbake_ps2 import blobs, irx, loader

SERIAL = re.compile(r"^([A-Z]{4})_(\d{3})\.(\d{2})$")
ELF32_PHDR = 32


class Ps2Plugin(ConsolePlugin):
    name = "ps2"
    title = "PlayStation 2"
    hash_algorithm = "sha256"
    report_kind = "disc"
    abi = Abi(name="eabi", processor="r5900", little=True, pointer_bits=32, register_bits=128, long_bits=64)
    families: ClassVar[dict[str, tuple[str, ...]]] = {
        "ee-gcc": ("-G0", "-EL", "-mips3", "-mcpu=r5900", "-mabi=eabi"),
        "gcc": ("-G0", "-EL", "-march=r5900", "-mabi=eabi", "-fno-PIC", "-mno-abicalls"),
    }
    asflags: tuple[str, ...] = ("-EL", "-march=r5900", "-mabi=eabi", "-G0", "--no-pad-sections")
    libraries: tuple[Library, ...] = (
        Library(
            folder="lib/sce",
            patterns=(r"^_?sce[A-Z]", r"^isce[A-Z]", r"^_?Sif[A-Z]", r"^_?iSif[A-Z]"),
            path_marks=("sce/ee/", "../sce/", "../"),
        ),
        Library(folder="lib/newlib", path_marks=("newlib/",)),
        Library(
            folder="lib/gcc",
            names=("__divdi3", "__udivdi3", "__moddi3", "__umoddi3", "__muldi3", "__ashldi3", "__lshrdi3"),
            patterns=(r"^__(float|fix|pack|unpack|neg|add|sub|mul|div|cmp|eq|ne|lt|le|gt|ge)[a-z]*[sd]f",),
            path_marks=("gcc/", "libgcc"),
        ),
    )

    @override
    def image_name(self, version: Version, program: Program) -> str:
        return program.name

    @override
    def header(self, version: Version, program: Program, title: str) -> dict[str, Any]:
        """The ELF header and program headers of the program. The disc keeps no title, country or release in
        the program, so those come from the project title and the `country` and `release` of `[[version]]`.
        """
        if program.elf is None:
            raise PluginError(f"version {version.name}: the program holds no ELF header")
        serial = SERIAL.match(program.name)
        return {
            "kind": "elf",
            "bytes": program.elf.ehsize + ELF32_PHDR * len(program.elf.segments),
            "entry_point": program.entry,
            "name": dict(version.facts).get("title", title),
            "game_id": f"{serial.group(1)}-{serial.group(2)}{serial.group(3)}" if serial else program.name,
            "country": version.fact("country"),
            "release": version.fact("release"),
            "sections": len(program.elf.sections),
            "segments": len(program.elf.segments),
        }

    @override
    def container_spans(self, program: Program, unclaimed: list[tuple[int, int]]) -> list[tuple[int, int]]:
        """Every unclaimed byte of an ELF is its format's: headers, tables, symbols, strings, debug data and fill.
        The assets of a disc live in files beside the program, so only a decoded block makes a blob.
        """
        return unclaimed

    @override
    def register_cli(self, subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        blobs.add_command(subparsers)

    @override
    def function_count(self, program: Program) -> int:
        if program.processor != loader.IOP:
            raise PluginError(f"{program.name} is no IOP module, so its functions have no count")
        regions = program.code_regions()
        return sum(irx.function_count(program.name, program.data[r.offset : r.offset + r.size]) for r in regions)

    @override
    def programs(self, dump: bytes, version: Version) -> list[Program]:
        return loader.load(dump, version)

    @override
    def unpack(self, dump: bytes, version: Version) -> Program:
        return loader.load(dump, version)[0]


plugin = Ps2Plugin()
