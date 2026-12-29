"""The one tracked config of the guard. A missing key, an unknown key or a wrong type stops the run."""

from __future__ import annotations

import dataclasses
import tomllib
import typing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from self_guard.finding import GuardError

CONFIG = "tools/self_guard.toml"


@dataclass(frozen=True)
class Paths:
    """The glob patterns, from the root of the repository, that name the files of each kind."""

    source: tuple[str, ...]
    tests: tuple[str, ...]
    text: tuple[str, ...]
    docs: tuple[str, ...]
    manifests: tuple[str, ...]


@dataclass(frozen=True)
class Limits:
    """The largest value each measure may take."""

    function_lines: int
    function_statements: int
    cyclomatic: int
    cognitive: int
    nesting: int
    parameters: int
    duplicate_tokens: int
    literal_length: int
    literal_repeats: int
    boolean_operators: int
    ternaries: int
    source_lines: int
    test_lines: int
    doc_lines: int
    test_cpu_ms: int


@dataclass(frozen=True)
class Words:
    """The words the guard refuses. A game is held as `length:digest`, so the config itself names none."""

    markers: tuple[str, ...]
    errors: tuple[str, ...]
    message_calls: tuple[str, ...]
    game_names: tuple[str, ...]
    game_features: tuple[str, ...]


@dataclass(frozen=True)
class Effects:
    """What reaches out of the process, and the few files that may."""

    env_allow: tuple[str, ...]
    socket_modules: tuple[str, ...]


@dataclass(frozen=True)
class Graph:
    """Where the packages lie, for the import rules."""

    core: str
    plugins: tuple[str, ...]
    tools: tuple[str, ...]


@dataclass(frozen=True)
class Module:
    """One node of the import graph: its files, the modules it may import and those it may import for types alone."""

    name: str
    files: tuple[str, ...]
    uses: tuple[str, ...] = ()
    types: tuple[str, ...] = ()


@dataclass(frozen=True)
class Config:
    """The whole config."""

    baseline: str
    never_baselined: tuple[str, ...]
    paths: Paths
    limits: Limits
    words: Words
    effects: Effects
    graph: Graph
    module: tuple[Module, ...]


def _texts(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(one, str) for one in value):
        raise GuardError(f"{where} is not a list of strings")
    return tuple(value)


def _scalar(value: object, kind: type, where: str) -> object:
    if type(value) is not kind:
        raise GuardError(f"{where} is not of type {kind.__name__}")
    if value in (0, ""):
        raise GuardError(f"{where} is empty")
    return value


def _value(value: object, kind: Any, where: str) -> object:  # noqa: ANN401 - a type hint read from a dataclass
    if kind in (int, str):
        return _scalar(value, kind, where)
    if dataclasses.is_dataclass(kind):
        return _record(value, typing.cast("type[Any]", kind), where)
    if typing.get_args(kind)[0] is str:
        return _texts(value, where)
    if not isinstance(value, list):
        raise GuardError(f"{where} is not a list of tables")
    return tuple(_record(one, Module, f"{where} {number}") for number, one in enumerate(value, 1))


def _record[T](table: object, kind: type[T], where: str) -> T:
    """A dataclass from a table. Every field without a default is required and no other key is known."""
    if not isinstance(table, dict):
        raise GuardError(f"{where} is not a table")
    hints = typing.get_type_hints(kind)
    unknown = sorted(set(table) - set(hints))
    if unknown:
        raise GuardError(f"{where} has the unknown key {unknown[0]}")
    fields = dataclasses.fields(typing.cast("Any", kind))
    required = {one.name for one in fields if one.default is dataclasses.MISSING}
    missing = sorted(required - set(table))
    if missing:
        raise GuardError(f"{where} has no key {missing[0]}")
    return kind(**{key: _value(value, hints[key], f"{where}.{key}") for key, value in table.items()})


def parse(text: str) -> Config:
    """The config a TOML text holds."""
    try:
        table = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise GuardError(f"{CONFIG}: {error}") from error
    return _record(table, Config, "config")


def load(root: Path) -> Config:
    """The config of the repository at `root`."""
    try:
        return parse((root / CONFIG).read_text(encoding="utf-8"))
    except OSError as error:
        raise GuardError(f"{CONFIG} cannot be read: {error}") from error
