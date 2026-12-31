"""The located random generator of a decomp: the functions that draw from it and the data symbols that keep its state.

`cakeunbake.toml` names them in `[rng]`, so a port knows what to seed for a test that reruns a problem spot. Both keys
are required and no other key is read.
"""

from __future__ import annotations

import tomllib

from cakeunbake.phase1.model import read_symbols
from cakeunbake.project import FILE_NAME, Project, ProjectError

KINDS = {"draws": "func", "state": "data"}
"""Each key of `[rng]` and the kind of symbol its names are."""


def _named(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(v, str) and v for v in value)


def unlocated(project: Project) -> int:
    """How much of the generator is not located.

    @param project the decomp
    @return 1 with no `[rng]` table, else one for each name and version whose symbol table lacks it
    """
    table = tomllib.loads((project.root / FILE_NAME).read_text(encoding="utf-8")).get("rng")
    if table is None:
        return 1
    if set(table) != set(KINDS) or not all(_named(names) for names in table.values()):
        raise ProjectError(f"{FILE_NAME}: [rng] takes exactly {', '.join(KINDS)}, each a list of one or more symbols")
    missing = 0
    for version in project.versions:
        held = {(s.name, s.kind) for s in read_symbols(project.version_dir(version.name))}
        missing += sum((name, kind) not in held for key, kind in KINDS.items() for name in table[key])
    return missing
