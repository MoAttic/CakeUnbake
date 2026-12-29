"""Read a case file and hear its witnesses. The file is TOML and belongs to the port."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from cakeunbake.parity.contract import Case, ParityError, Role, Rule, Statement, Witness, registry
from cakeunbake.parity.program import Program
from cakeunbake.parity.settings import Settings

SCHEMA = "cakeunbake.case/1"


@dataclass(frozen=True)
class Book:
    """An opened case file: the case, the witness of each role with its table, and the table they share."""

    case: Case
    witnesses: Mapping[Role, tuple[Witness, Settings]]
    shared: Settings
    whole: Settings

    def hear(self, inputs: Mapping[str, Path]) -> dict[Role, Statement]:
        """The statement of every witness. A key of the file that none of them read is refused."""
        told = {role: witness.testify(own, self.shared, inputs) for role, (witness, own) in self.witnesses.items()}
        self.whole.close()
        return told


def _rule(row: Settings) -> Rule:
    roles = tuple(Role)
    if row.has("roles"):
        named = row.texts("roles")
        unknown = sorted(set(named) - set(Role))
        if unknown:
            raise ParityError(f"{row.where} names no witness {', '.join(unknown)}")
        roles = tuple(Role(name) for name in named)
    waiver = row.text("waiver") if row.has("waiver") else ""
    return Rule(row.text("prefix"), row.text("unit"), row.number("tolerance"), roles, waiver)


def _witness(own: Settings, installed: Mapping[str, Witness]) -> Witness:
    name = own.text("use")
    if name not in installed:
        raise ParityError(f"{own.where} uses no installed witness {name}: there are {', '.join(sorted(installed))}")
    return installed[name]


def load(path: Path) -> Book:
    """Open a case file."""
    try:
        whole = Settings(tomllib.loads(path.read_text(encoding="utf-8")), path.name)
    except tomllib.TOMLDecodeError as error:
        raise ParityError(f"{path.name} is no TOML: {error}") from error
    if whole.text("schema") != SCHEMA:
        raise ParityError(f"{path.name} has not the schema {SCHEMA}")
    rules = tuple(_rule(row) for row in whole.tables("rules"))
    case = Case(whole.text("name"), whole.text("title"), whole.table("inputs").named_texts(), rules)
    program = Program()
    installed = {**registry(), program.name: program}
    tables = whole.table("witness")
    owned = {role: tables.table(role) for role in Role}
    return Book(case, {r: (_witness(own, installed), own) for r, own in owned.items()}, whole.table("shared"), whole)
