"""An IOP relocatable module (IRX): a MIPS ELF whose `.iopmod` section names the module and gives its version."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from cakeunbake.binary.elf import Elf, ElfError
from cakeunbake.plugin import PluginError

ET_SCE_IOPRELEXEC = 0xFF80
"""The ELF type of an IOP module."""
SHT_SCE_IOPMOD = 0x70000080
"""The section type of the module record."""
EM_MIPS = 8
MODULE_RECORD = struct.Struct("<6IH")
"""The record: info address, entry, gp, text, data and bss sizes, then the version. The name follows."""


@dataclass(frozen=True)
class Module:
    """One IOP module: its ELF and the fields of its `.iopmod` record."""

    name: str
    version: int
    elf: Elf


def read_elf(label: str, image: bytes) -> Elf:
    """The ELF of a little endian MIPS program with every section inside the image, or a refusal."""
    try:
        elf = Elf.parse(image)
    except (ElfError, struct.error, IndexError) as error:
        raise PluginError(f"{label} is no ELF program: {error}") from error
    if elf.machine != EM_MIPS or not elf.little:
        raise PluginError(f"{label} is no little endian MIPS program")
    for section in elf.sections:
        if not section.nobits and section.offset + section.size > len(image):
            raise PluginError(f"{label}: section {section.name} runs past the end of the file")
    return elf


def parse(label: str, image: bytes) -> Module:
    """The module of the bytes of an IRX file, refused unless it is one."""
    elf = read_elf(label, image)
    if elf.type != ET_SCE_IOPRELEXEC:
        raise PluginError(f"{label} is no IOP module: its ELF type is {elf.type:#06x}")
    found = [s for s in elf.sections if s.type == SHT_SCE_IOPMOD]
    if len(found) != 1:
        raise PluginError(f"{label} holds {len(found)} module records, not one")
    record = elf.section_bytes(found[0])
    name = record[MODULE_RECORD.size :]
    if len(record) <= MODULE_RECORD.size or name.find(b"\0") != len(name) - 1:
        raise PluginError(f"{label}: the module record holds no terminated name")
    version = MODULE_RECORD.unpack_from(record)[-1]
    return Module(name=name[:-1].decode("latin-1"), version=version, elf=elf)
