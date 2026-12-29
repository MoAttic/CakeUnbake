"""The parity case seam: what a port repository implements to have its behavior and its assets checked.

A case asks three witnesses for the same named facts. `source` answers from the decomp, `reference` from the original
program in an emulator and `port` from what the port ships. The witnesses MUST NOT share a decoder, for two readings by
one reader agree on its mistakes. A rule says for each fact its unit, its tolerance and who has to answer.

The core ships no case. A package adds one under the entry point group `cakeunbake.parity`, as a `ParityCase` instance
named like its entry point.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from importlib.metadata import entry_points
from pathlib import Path

GROUP = "cakeunbake.parity"
CHANNELS = 4


class ParityError(ValueError):
    """A case that cannot be found, a witness that cannot answer, or a rule that proves nothing."""


class Role(StrEnum):
    """The witnesses, in the order of trust: the first one that answers a fact is what the others are held to."""

    SOURCE = "source"
    REFERENCE = "reference"
    PORT = "port"


@dataclass(frozen=True)
class Picture:
    """RGBA8 pixels, row by row from the top."""

    width: int
    height: int
    rgba: bytes

    def __post_init__(self) -> None:
        if min(self.width, self.height) < 1 or len(self.rgba) != self.width * self.height * CHANNELS:
            raise ParityError(f"a picture of {self.width}x{self.height} holds {len(self.rgba)} bytes")


Value = int | float | str | tuple[float, ...] | Picture


@dataclass(frozen=True)
class Rule:
    """How every fact whose name starts with `prefix` is judged.

    `tolerance` is the largest difference that passes, of a number, of each part of a tuple, or of each color channel
    of a picture. Text has none. A rule that lets a witness off needs a `waiver`, which the report prints.
    """

    prefix: str
    unit: str
    tolerance: float = 0
    roles: tuple[Role, ...] = tuple(Role)
    waiver: str = ""

    def __post_init__(self) -> None:
        if not self.prefix or not self.unit:
            raise ParityError(f"the parity rule {self.prefix!r} needs a prefix and a unit")
        if not math.isfinite(self.tolerance) or self.tolerance < 0:
            raise ParityError(f"the parity rule {self.prefix} has the tolerance {self.tolerance}")
        if len(set(self.roles)) != len(self.roles) or len(self.roles) < 2:
            raise ParityError(f"the parity rule {self.prefix} needs two different witnesses or more")
        if bool(self.waiver) != (len(self.roles) < len(Role)):
            raise ParityError(f"the parity rule {self.prefix} needs a waiver exactly when it lets a witness off")


@dataclass(frozen=True)
class Statement:
    """What one witness saw. `evidence` names its inputs by digest or version, never by path or time."""

    evidence: Mapping[str, str]
    facts: Mapping[str, Value]


@dataclass(frozen=True)
class ParityCase:
    """The base every case extends. `inputs` maps the name of each path the case needs to what it is."""

    name: str = ""
    title: str = ""
    inputs: Mapping[str, str] = field(default_factory=dict)
    rules: tuple[Rule, ...] = ()

    def testify(self, role: Role, inputs: Mapping[str, Path]) -> Statement:
        """Every fact this witness can answer. It raises ParityError rather than leave one out in silence."""
        raise NotImplementedError


def registry() -> dict[str, ParityCase]:
    """Every installed case, by name."""
    found: dict[str, ParityCase] = {}
    for entry in sorted(entry_points(group=GROUP), key=lambda e: e.name):
        loaded = entry.load()
        if not isinstance(loaded, ParityCase):
            raise ParityError(f"the entry point {entry.name} of {GROUP} is not a ParityCase instance")
        if loaded.name != entry.name:
            raise ParityError(f"the entry point {entry.name} of {GROUP} loads a case named {loaded.name}")
        if entry.name in found:
            raise ParityError(f"the case name {entry.name} is claimed twice")
        found[entry.name] = loaded
    return found


def load(name: str) -> ParityCase:
    """The installed case of this name."""
    cases = registry()
    if name not in cases:
        raise ParityError(f"no parity case named {name}: the installed cases are {', '.join(cases) or 'none'}")
    return cases[name]


def named_inputs(case: ParityCase, pairs: list[str]) -> dict[str, Path]:
    """The paths of `name=path` arguments. A missing, unknown, repeated or absent one is refused."""
    given: dict[str, Path] = {}
    for pair in pairs:
        name, found, path = pair.partition("=")
        if not found or name not in case.inputs or name in given:
            raise ParityError(f"{case.name} takes each of {', '.join(sorted(case.inputs))} once, not {pair!r}")
        given[name] = Path(path)
        if not given[name].exists():
            raise ParityError(f"the input {name} of {case.name} does not exist: {path}")
    missing = sorted(set(case.inputs) - set(given))
    if missing:
        raise ParityError(f"{case.name} needs {', '.join(f'{m} ({case.inputs[m]})' for m in missing)}")
    return given
