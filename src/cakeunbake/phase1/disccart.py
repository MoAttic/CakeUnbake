"""The disc cart: the report of a project with a `[disc]` table counts its whole disc.

The boot program keeps the figures the report measured. Every other program counts as unmatched code and data, and
the rest of the disc comes from `disc.tsv`. A machine with the disc writes that file from the disc. A machine without
one reads the tracked file, and both add the same rows up.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from cakeunbake.binary.sector import SECTOR, USER
from cakeunbake.phase1 import disc, discmodules, discpart
from cakeunbake.phase1.disc import BLOBS, CODE, CONTAINER, DATA, DiscError, Row
from cakeunbake.project import DiscSpec

if TYPE_CHECKING:
    from cakeunbake.phase1.report import Measured
    from cakeunbake.plugin import ConsolePlugin
    from cakeunbake.program import Program
    from cakeunbake.project import Project, Version

TABLE = "disc.tsv"
DISC, SIZE, SHA256, PROGRAM_LIST = disc.DISC, "size", "sha256", "programs"
FIGURES = ("decoded", "estimate", "total")
TOTAL, ALIGNMENT, SLACK, IMAGE, KINDS = "total", "alignment", "slack", "image", "kinds"


def track(project: Project, plugin: ConsolePlugin, version: Version, program: Program, measured: Measured) -> Measured:
    """The measured version with the cart of its whole disc, or as it is when the project tracks no disc."""
    spec = project.disc
    if spec is None:
        return measured
    table = project.version_dir(version.name) / TABLE
    image = project.root / version.fact(DISC)
    disc_hash = version.fact("disc_hash").lower()
    modules = project.version_dir(version.name) / discmodules.TABLE
    if image.is_file():
        raw = disc.read_raw(image)
        rows = _from_image(project, spec, plugin, version, raw)
        disc.check(rows, disc_hash)
        disc.write(table, rows)
        discmodules.write(modules, plugin, plugin.programs(disc.volume_of(raw), version))
    rows = disc.read(table)
    disc.check(rows, disc_hash)
    cart = discmodules.counted(modules, disc_cart(measured.cart, program, rows))
    return replace(measured, cart=cart)


def _from_image(project: Project, spec: DiscSpec, plugin: ConsolePlugin, version: Version, raw: bytes) -> list[Row]:
    build = project.build / version.name
    decoded = build / "blobs-decoded.json"
    if project.blobs_declared and not decoded.is_file():
        raise DiscError(f"{decoded} is not there: this project declares blob decoding")
    programs = plugin.programs(disc.volume_of(raw), version)
    inputs = discpart.Inputs(
        spec, programs, discpart.read_object(build / "disc-splits.json"), discpart.read_list(decoded)
    )
    return discpart.partition(raw, inputs)


def _programs(rows: Sequence[Row]) -> dict[str, dict[str, Any]]:
    """The size and the code, data and container bytes of each program, the boot program first."""
    boot = rows[1].program
    found = {boot: _program_entry(boot, "", "")}
    for row in rows[disc.HEADER_ROWS :]:
        if not row.program:
            continue
        entry = found.setdefault(row.program, _program_entry(row.program, "", ""))
        entry.update(processor=row.processor, sha256=row.sha256)
        entry[SIZE] += row.size
        entry[row.bucket] += row.size
    return found


def _program_entry(path: str, processor: str, sha256: str) -> dict[str, Any]:
    return {"path": path, "processor": processor, SHA256: sha256, SIZE: 0, CODE: 0, DATA: 0, CONTAINER: 0}


def _check_boot(cart: dict[str, Any], program: Program, boot: dict[str, Any]) -> None:
    """The rows of the boot program are the program the report measured."""
    if boot[SHA256] != disc.digest(program.data) or boot[SIZE] != len(program.data):
        raise DiscError(f"{TABLE} holds another boot program than the dump of the version")
    held = cart[CONTAINER]
    for bucket in (CODE, DATA):
        if boot[bucket] != cart[bucket][TOTAL] + held[ALIGNMENT][bucket] + held[SLACK][bucket]:
            raise DiscError(f"{TABLE} and the report count other {bucket} bytes in the boot program")
    if boot[CONTAINER] != held[IMAGE] or cart[BLOBS][TOTAL]:
        raise DiscError(f"{TABLE} and the report count other container bytes in the boot program")
    if cart["packed_rom"][TOTAL] or cart[CODE]["packed"][TOTAL] or cart[DATA]["packed"][TOTAL]:
        raise DiscError("a disc report counts no compressed blocks")


def _blobs(rows: Sequence[Row]) -> dict[str, Any]:
    kinds: dict[str, dict[str, int]] = {}
    for row in (r for r in rows if r.bucket == BLOBS):
        entry = kinds.setdefault(row.kind, dict.fromkeys(FIGURES, 0))
        entry["decoded"] += row.decoded
        entry["estimate"] += row.estimate
        entry[TOTAL] += row.size
    return {**{f: sum(k[f] for k in kinds.values()) for f in FIGURES}, KINDS: kinds}


def _container(measured: dict[str, Any], rows: Sequence[Row]) -> dict[str, Any]:
    kinds = dict.fromkeys(disc.CONTAINER_KINDS, 0)
    for row in (r for r in rows if r.bucket == CONTAINER):
        kinds[row.kind] += row.size
    image = sum(kinds.values())
    padding = sum(sum(measured[part].values()) for part in (ALIGNMENT, SLACK))
    return {**measured, TOTAL: image + padding, IMAGE: image, KINDS: kinds}


def disc_cart(cart: dict[str, Any], program: Program, rows: Sequence[Row]) -> dict[str, Any]:
    """The cart of the whole disc from the cart of the boot program and the rows of the disc."""
    disc_row, iso = rows[0], rows[1]
    found = _programs(rows)
    boot, *others = found.values()
    _check_boot(cart, program, boot)
    out = dict(cart)
    for bucket in (CODE, DATA):
        out[bucket] = {**cart[bucket], TOTAL: cart[bucket][TOTAL] + sum(p[bucket] for p in others)}
    boot.update({bucket: cart[bucket][TOTAL] for bucket in (CODE, DATA, CONTAINER)})
    out[BLOBS] = _blobs(rows)
    out[CONTAINER] = _container(cart[CONTAINER], rows)
    out[PROGRAM_LIST] = [boot, *others]
    out[DISC] = {"media": disc.MEDIA, "sector": SECTOR, "sectors": iso.size // USER, "iso_sha256": iso.sha256}
    out["rom_size"], out[SHA256] = disc_row.size, disc_row.sha256
    held = sum(out[bucket][TOTAL] for bucket in (CODE, DATA, BLOBS, CONTAINER))
    if held != disc_row.size:
        raise DiscError(f"code, data, blobs and container take {held} of {disc_row.size} disc bytes")
    return out


def _kind_problems(container: dict[str, Any], blobs: dict[str, Any]) -> list[str]:
    out: list[str] = []
    if sum(container[KINDS].values()) != container[IMAGE]:
        out.append("container kinds do not add up to the container image")
    for figure in FIGURES:
        if sum(kind[figure] for kind in blobs[KINDS].values()) != blobs[figure]:
            out.append(f"blob kinds do not add up to the blobs {figure}")
    return out


def problems(cart: dict[str, Any]) -> list[str]:
    """The disc sums a cart breaks, none for a cart of no disc. A cart that lacks a figure raises KeyError."""
    if DISC not in cart:
        return []
    container, programs = cart[CONTAINER], cart[PROGRAM_LIST]
    out = _kind_problems(container, cart[BLOBS])
    for bucket in (CODE, DATA):
        if sum(p[bucket] for p in programs) != cart[bucket][TOTAL]:
            out.append(f"programs do not add up to the {bucket} total")
    room = container[KINDS][disc.PROGRAMS] + sum(sum(container[part].values()) for part in (ALIGNMENT, SLACK))
    if sum(p[CONTAINER] for p in programs) > room:
        out.append("programs take more container bytes than the disc holds for them")
    if cart["rom_size"] != cart[DISC]["sectors"] * cart[DISC]["sector"]:
        out.append("the image is not its sectors")
    return out
