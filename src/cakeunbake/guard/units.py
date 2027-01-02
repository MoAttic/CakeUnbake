"""The sources of the mapped code that lie outside the source folder, such as the SDK a game was built with.

A proof that no code does something has to read all of the code. The map of each version names every unit of it.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path

from cakeunbake.language import is_header
from cakeunbake.phase1.model import Unit, read_units
from cakeunbake.project import Project

_INCLUDE = re.compile(r"^[ \t]*#[ \t]*include[ \t]*[\"<]([^\">\n]+)[\">]", re.M)


def all_sources(project: Project, tracked: list[Path]) -> tuple[list[Path], str]:
    """The tracked files, then those of the units that are not among them, with the headers they include.

    The second value names a code unit whose source is not in the tree, or is empty when every one has its source.
    A data unit is read too, since its tables may hold the address of a function.
    """
    known = set(tracked)
    found: list[Path] = []
    missing = ""
    code = _code_units(project)
    for name in sorted(code | _data_units(project)):
        path = _first(name, (project.root, project.src))
        if path is None:
            missing = missing or (name if name in code else "")
        elif path not in known:
            known.add(path)
            found.append(path)
    for path in found:
        for name in _INCLUDE.findall(path.read_text(encoding="utf-8", errors="replace")):
            header = _first(name, (path.parent, *project.include))
            if header is not None and is_header(header.name) and header not in known:
                known.add(header)
                found.append(header)
    return [*tracked, *found], missing


def unseen_data(project: Project) -> str:
    """A data unit whose source is not in the tree, so that it may hold any address, or an empty string."""
    names = sorted(_data_units(project))
    return next((name for name in names if _first(name, (project.root, project.src)) is None), "")


def _data_units(project: Project) -> set[str]:
    return {unit.path for unit in _units(project) if unit.kind != "code"}


def _units(project: Project) -> list[Unit]:
    folders = [project.version_dir(version.name) for version in project.versions]
    return [unit for folder in folders if (folder / "units.tsv").is_file() for unit in read_units(folder)]


def _code_units(project: Project) -> set[str]:
    return {unit.path for unit in _units(project) if unit.kind == "code" and not unit.path.startswith("unmapped/")}


def _first(name: str, folders: Iterable[Path]) -> Path | None:
    tried = (Path(os.path.normpath(folder / name)) for folder in folders)
    return next((path for path in tried if path.is_file()), None)
