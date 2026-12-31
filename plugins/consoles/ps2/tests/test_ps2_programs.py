"""IOP modules, IOP images and every program of a disc, on images built in memory."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest
import synth
from conftest import ps2_elf

from cakeunbake.plugin import PluginError
from cakeunbake.project import Version
from cakeunbake_ps2 import iopimage, irx, loader
from cakeunbake_ps2 import plugin as ps2

BOOT = b"BOOT2 = cdrom0:\\SLUS_000.01;1\r\n"
VERSION = Version("us", Path("x"))


def build_irx(name: bytes = b"sio2man\0", records: int = 1, kind: int = irx.ET_SCE_IOPRELEXEC) -> bytes:
    """A module with 32 bytes of code, 8 of read only data, 4 of data and 16 of bss."""
    record = irx.MODULE_RECORD.pack(0, 0, 0, 32, 12, 16, 0x0102) + name
    sections = [synth.Sec(".iopmod", type=irx.SHT_SCE_IOPMOD, data=record)] * records
    sections += [
        synth.Sec(".text", flags=synth.SHF_ALLOC | synth.SHF_EXEC, addr=0, data=bytes(32)),
        synth.Sec(".rodata", flags=synth.SHF_ALLOC, addr=32, data=bytes(8)),
        synth.Sec(".data", flags=synth.SHF_ALLOC | synth.SHF_WRITE, addr=40, data=bytes(4)),
        synth.Sec(".bss", type=8, flags=synth.SHF_ALLOC | synth.SHF_WRITE, addr=48, size=16),
    ]
    image = bytearray(synth.build_elf(synth.ElfSpec(little=True, sections=sections, relocatable=True)))
    struct.pack_into("<H", image, 16, kind)
    return bytes(image)


def build_image(files: list[tuple[str, bytes]]) -> bytes:
    """An IOP image of RESET, ROMDIR and the files."""
    directory = (len(files) + 3) * iopimage.ROW.size
    rows = [("RESET", b""), ("ROMDIR", bytes(directory)), *files]
    table = b"".join(iopimage.ROW.pack(name.encode(), 0, len(data)) for name, data in rows) + bytes(iopimage.ROW.size)
    body = b"".join(data + bytes(-len(data) % iopimage.ALIGNMENT) for _name, data in files)
    return table + body


def test_a_module_gives_its_name_and_version() -> None:
    module = irx.parse("A.IRX", build_irx())
    assert (module.name, module.version) == ("sio2man", 0x0102)


@pytest.mark.parametrize(
    ("image", "reason"),
    [
        (build_irx(kind=1), "no IOP module"),
        (build_irx(records=0), "0 module records"),
        (build_irx(records=2), "2 module records"),
        (build_irx(name=b"open"), "no terminated name"),
        (build_irx(name=b""), "no terminated name"),
        (build_irx()[:120], "no ELF program"),
        (b"text", "no ELF program"),
    ],
)
def test_bytes_that_are_no_module_are_refused(image: bytes, reason: str) -> None:
    with pytest.raises(PluginError, match=reason):
        irx.parse("A.IRX", image)


def test_an_image_lists_each_file_on_its_step() -> None:
    image = build_image([("ONE", b"abc"), ("TWO", bytes(17))])
    entries = iopimage.parse("IOP.IMG", image)
    assert [(e.name, e.size) for e in entries] == [("RESET", 0), ("ROMDIR", 80), ("ONE", 3), ("TWO", 17)]
    assert [e.offset for e in entries] == [0, 0, 80, 96]
    assert image[entries[2].offset :][:3] == b"abc"


def test_broken_images_are_refused() -> None:
    good = build_image([("ONE", b"abc")])
    with pytest.raises(PluginError, match="no empty row"):
        iopimage.parse("I", good[:48])
    with pytest.raises(PluginError, match="runs past"):
        iopimage.parse("I", good[:-16])
    with pytest.raises(PluginError, match="RESET and ROMDIR"):
        iopimage.parse("I", bytes(32))
    wrong = bytearray(good)
    struct.pack_into("<I", wrong, iopimage.ROW.size + 12, 8)
    with pytest.raises(PluginError, match="directory of 64 bytes"):
        iopimage.parse("I", bytes(wrong))


def test_a_disc_gives_every_program_with_the_boot_program_first() -> None:
    module = build_irx()
    image = build_image([("SIFCMD", module), ("IOPBTCONF", b"SIFCMD\n")])
    disc = synth.iso(
        {
            "SYSTEM.CNF": BOOT,
            "SLUS_000.01": ps2_elf(),
            "A.IRX": module,
            "IOP.IMG": image,
            "OTHER.ELF": ps2_elf(),
            "MOVIE.BIN": bytes(3000),
        }
    )
    programs = loader.load(disc, VERSION)
    assert [p.name for p in programs] == ["SLUS_000.01", "A.IRX", "IOP.IMG/SIFCMD", "OTHER.ELF"]
    assert programs[1].data == programs[2].data == module
    assert ("module", "sio2man") in programs[1].facts
    assert ("module version", "1.2") in programs[1].facts
    assert [(r.name, r.code, r.nobits) for r in programs[2].regions] == [
        (".text", True, False),
        (".rodata", False, False),
        (".data", False, False),
        (".bss", False, True),
    ]
    assert ps2.unpack(disc, VERSION).name == "SLUS_000.01"


def test_a_lone_program_is_the_only_program() -> None:
    assert [p.name for p in loader.load(ps2_elf(), VERSION)] == ["program"]


@pytest.mark.parametrize(
    ("name", "data", "reason"),
    [
        ("BAD.IRX", b"not a module", "no ELF file"),
        ("BAD.IRX", ps2_elf(), "no IOP module"),
        ("BAD.ELF", b"\x7fELF", "no ELF program"),
        ("IOP.IMG", iopimage.MAGIC + bytes(22), "RESET and ROMDIR"),
    ],
)
def test_a_broken_program_file_of_a_disc_is_refused(name: str, data: bytes, reason: str) -> None:
    disc = synth.iso({"SYSTEM.CNF": BOOT, "SLUS_000.01": ps2_elf(), name: data})
    with pytest.raises(PluginError, match=reason):
        loader.load(disc, VERSION)
