"""hygiene.data-stub: no source file only includes the dump assembly of a unit that is data in every version.

Such a unit is linked from the dump with no source file, so the file stands for nothing.
"""

from __future__ import annotations

import re
from pathlib import Path

from cakeunbake.guard.finding import Finding
from cakeunbake.phase1.model import read_units, units_path
from cakeunbake.project import Project

COMMENT = re.compile(rb"/\*.*?\*/|//[^\n]*", re.S)
INCLUDE = re.compile(rb'^\s*#\s*include\s*[<"][^\n]*$', re.M)


def data_only_paths(project: Project) -> set[str]:
    """The unit paths whose every piece is data in every version that lists them."""
    data: set[str] = set()
    other: set[str] = set()
    for version in project.versions:
        folder = project.version_dir(version.name)
        if not units_path(folder).is_file():
            continue
        kinds: dict[str, set[str]] = {}
        for unit in read_units(folder):
            kinds.setdefault(unit.path, set()).add(unit.kind)
        found = {path for path, seen in kinds.items() if seen == {"data"}}
        data |= found
        other |= kinds.keys() - found
    return data - other


def is_stub(unit: str, source: bytes) -> bool:
    """True when the source of the unit holds nothing but the include of its own dump assembly."""
    body = INCLUDE.sub(b"", COMMENT.sub(b"", source))
    own = rb'__asm__\s*\(\s*"\.include\s+\\"asm/' + re.escape(unit.encode()) + rb'\.\d+\.s\\""\s*\)\s*;'
    return re.fullmatch(rb"\s*" + own + rb"\s*", body) is not None


def check(project: Project) -> list[Finding]:
    """One finding for every stub of a data only unit in the source folder."""
    out: list[Finding] = []
    for unit in sorted(data_only_paths(project)):
        path: Path = project.src / unit
        if path.is_file() and is_stub(unit, path.read_bytes()):
            rel = path.relative_to(project.root).as_posix()
            message = "a stub of a data only unit, which links from the dump with no source file"
            out.append(Finding("hygiene.data-stub", rel, message))
    return out
