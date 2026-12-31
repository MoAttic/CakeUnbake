"""The functions of the programs of a disc after the boot program, and `versions/<v>/modules.tsv`.

Such a program has no judged functions, so each of its functions counts as unmatched in the functions total. A
machine with the disc writes `modules.tsv` from the programs. A machine without one reads the tracked file, which
MUST name exactly the programs of `disc.tsv` after the boot program.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cakeunbake import tsv
from cakeunbake.phase1 import disc

if TYPE_CHECKING:
    from cakeunbake.plugin import ConsolePlugin
    from cakeunbake.program import Program

TABLE = "modules.tsv"
PATH, DIGEST, FUNCTIONS = "path", "sha256", "functions"
COLUMNS = (PATH, DIGEST, FUNCTIONS)


def write(path: Path, plugin: ConsolePlugin, programs: Sequence[Program]) -> None:
    """The row of each program after the boot program."""
    rows = [(p.name, disc.digest(p.data), str(plugin.function_count(p))) for p in programs[1:]]
    tsv.write(path, COLUMNS, rows)


def counted(path: Path, cart: dict[str, Any]) -> dict[str, Any]:
    """The disc cart with the functions of those programs in its functions total."""
    if tsv.columns(path) != list(COLUMNS):
        raise disc.DiscError(f"{path} is not a table of {', '.join(COLUMNS)}: run cakeunbake report with the disc")
    rows = tsv.read(path)
    listed = sorted((row[PATH], row[DIGEST]) for row in rows)
    if listed != sorted((p[PATH], p[DIGEST]) for p in cart["programs"][1:]):
        raise disc.DiscError(f"{path} does not list the programs of disc.tsv")
    held = cart[FUNCTIONS]
    total = held["total"] + sum(int(row[FUNCTIONS]) for row in rows)
    return {**cart, FUNCTIONS: {**held, "total": total}}
