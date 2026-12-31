"""`[guard] hand_written`: the routines proven to be hand-written assembly, whose inline assembly is no cheat.

Each entry is `path:function`, the path from the root of the tree. A listed routine counts only while its own body
holds a comment that starts `Hand-written assembly:` and says why: a fixed register ABI, a trapping loop or an
instruction only the hardware has. Every other rule still judges the routine.
"""

from __future__ import annotations

import re

from cakeunbake.guard.hardware import bodies
from cakeunbake.guard.source import strip
from cakeunbake.project import Project, ProjectError

EVIDENCE = re.compile(r"(?://|/\*)\s*Hand-written assembly:\s*(?!\*/)\S")
KEY = "cakeunbake.toml: guard.hand_written"


def _require(project: Project, source: str, name: str) -> None:
    path = project.root / source
    if not path.is_file():
        raise ProjectError(f"{KEY}: {source} is no file")
    text = path.read_text(encoding="utf-8", errors="replace")
    listed = bodies(strip(text), frozenset({name}))
    if not listed:
        raise ProjectError(f"{KEY}: {source} defines no function {name}")
    if not all(EVIDENCE.search(text[d.start : d.end]) for d in listed):
        raise ProjectError(f"{KEY}: {source}: {name} holds no 'Hand-written assembly:' comment")


def hand_written(project: Project) -> dict[str, frozenset[str]]:
    """The listed routines of each source, every one of them proven by its own body."""
    value = project.guard.get("hand_written", [])
    if not isinstance(value, list) or not all(isinstance(v, str) and v.count(":") == 1 for v in value):
        raise ProjectError(f"{KEY} must be a list of path:function entries")
    found: dict[str, set[str]] = {}
    for entry in value:
        source, name = entry.split(":")
        _require(project, source, name)
        found.setdefault(source, set()).add(name)
    return {source: frozenset(names) for source, names in found.items()}
