"""Loading a PlayStation 2 dump: a disc image (ISO 9660 in 2048 or 2352 byte sectors), or one program file alone.

A disc holds several programs: the EE program the boot line of SYSTEM.CNF names (unless the project names another),
any other EE program, each IOP module file and each module inside an IOP image.
"""

from __future__ import annotations

import re

from cakeunbake.binary.elf import ET_EXEC, Elf
from cakeunbake.binary.iso9660 import Entry, Iso9660, IsoError
from cakeunbake.plugin import PluginError
from cakeunbake.program import Program, Region
from cakeunbake.project import Version
from cakeunbake_ps2 import iopimage, irx

BOOT_LINE = re.compile(r"^\s*BOOT2?\s*=\s*cdrom0?:\\?([^;\s]+)", re.I | re.M)
CODE_SECTIONS = (".text", ".vutext", ".init", ".fini")
CONTAINER_SECTIONS = (".reginfo",)
"""Loaded sections that are the format's own records, not data of the game."""
ELF_MAGIC = b"\x7fELF"
MODULE_SUFFIX = ".IRX"
EE, IOP = "r5900", "r3000"
"""The processor of a program and of a module."""

Container = list[tuple[str, int, str]]
"""The path, size and hash of every file of the disc that held the program."""


def boot_program(disc: Iso9660) -> str:
    match = BOOT_LINE.search(disc.read("SYSTEM.CNF").decode("latin-1"))
    if match is None:
        raise PluginError("SYSTEM.CNF holds no BOOT2 line")
    return match.group(1).replace("\\", "/").lstrip("/")


def _program(name: str, label: str, elf: Elf, facts: list[tuple[str, str]], processor: str = EE) -> Program:
    """A program of an ELF, with its loaded sections as regions, from the file `label` names."""
    return Program(
        name=name,
        data=elf.data,
        little=True,
        entry=elf.entry,
        regions=[
            Region(s.name, s.offset, s.addr, s.size, code=s.code or s.name in CODE_SECTIONS, nobits=s.nobits)
            for s in elf.sections
            if s.loaded and s.size and s.name not in CONTAINER_SECTIONS
        ],
        elf=elf,
        source=label,
        processor=processor,
        facts=[
            ("program", label),
            ("entry point", f"0x{elf.entry:08x}"),
            ("flags", f"0x{elf.flags:08x}"),
            ("sections", str(len(elf.sections))),
            ("segments", str(len(elf.segments))),
            *facts,
        ],
    )


def _module(path: str, image: bytes) -> Program:
    """The program of an IOP module, named by its path on the disc."""
    module = irx.parse(path, image)
    major, minor = divmod(module.version, 0x100)
    facts = [("module", module.name), ("module version", f"{major}.{minor}")]
    return _program(path, path, module.elf, facts, IOP)


def _image_modules(path: str, image: bytes) -> list[Program]:
    """The program of every module inside an IOP image. Its other files are no programs."""
    out: list[Program] = []
    for entry in iopimage.parse(path, image):
        data = image[entry.offset : entry.offset + entry.size]
        if data.startswith(ELF_MAGIC):
            module = _module(f"{path}/{entry.name}", data)
            module.source, module.offset = path, entry.offset
            out.append(module)
    return out


def _file_programs(disc: Iso9660, entry: Entry) -> list[Program]:
    """The programs one file of the disc holds, none for a file of another kind."""
    head = disc.extent(entry.lba, min(entry.size, len(iopimage.MAGIC)))
    named_module = entry.path.upper().endswith(MODULE_SUFFIX)
    if head.startswith(ELF_MAGIC):
        image = disc.extent(entry.lba, entry.size)
        elf = irx.read_elf(entry.path, image)
        if elf.type == ET_EXEC and not named_module:
            return [_program(entry.path, entry.path, elf, [])]
        return [_module(entry.path, image)]
    if iopimage.is_image(head):
        return _image_modules(entry.path, disc.extent(entry.lba, entry.size))
    if named_module:
        raise PluginError(f"{entry.path} is no IOP module: it is no ELF file")
    return []


def _from_disc(dump: bytes, named: str) -> list[Program]:
    try:
        disc = Iso9660(dump)
    except IsoError as error:
        raise PluginError(f"the dump is no EE program and no disc: {error}") from error
    chosen = named or boot_program(disc)
    main = _program(chosen.rsplit("/", 1)[-1], chosen, irx.read_elf(chosen, disc.read(chosen)), [])
    main.source = next(e.path for e in disc.files() if e.path.upper() == chosen.lstrip("/").upper())
    main.container = [(e.path, e.size, disc.sha256(e)) for e in disc.files()]
    wanted = chosen.lstrip("/").upper()
    others = (program for e in disc.files() if e.path.upper() != wanted for program in _file_programs(disc, e))
    return [main, *others]


def load(dump: bytes, version: Version) -> list[Program]:
    """Every program of a dump, the one the build recreates first. A program file alone is the only one."""
    if not dump.startswith(ELF_MAGIC):
        return _from_disc(dump, version.program)
    label = version.program or "program"
    return [_program(label.rsplit("/", 1)[-1], label, irx.read_elf(label, dump), [])]
