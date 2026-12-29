"""A made up repository for the tests of the self guard. Its words and its graph name nothing real."""

from __future__ import annotations

import dataclasses
from textwrap import dedent

from self_guard.boundary import digest
from self_guard.config import Config, Effects, Graph, Limits, Module, Paths, Words
from self_guard.source import PythonFile, TextFile, Tree

LIMITS = Limits(
    function_lines=6,
    function_statements=4,
    cyclomatic=3,
    cognitive=3,
    nesting=2,
    parameters=2,
    duplicate_tokens=12,
    literal_length=4,
    literal_repeats=2,
    boolean_operators=2,
    ternaries=1,
    source_lines=20,
    test_lines=20,
    doc_lines=20,
    test_cpu_ms=100,
)
CONFIG = Config(
    baseline="guard.baseline",
    never_baselined=("graph.*",),
    paths=Paths(("core/*.py",), ("tests/*.py",), ("bin/*",), ("docs/*.md",), ("pyproject.toml",)),
    limits=LIMITS,
    words=Words(
        markers=("LATER",),
        errors=("whoops",),
        message_calls=("Finding",),
        game_names=(digest("Toy Racer"), digest("blobby")),
        game_features=(digest("zap gun"), digest("goo")),
    ),
    effects=Effects(env_allow=("core/settings.py",), socket_modules=("socket", "http.client")),
    graph=Graph(core="core", plugins=("plugins/*/*",), tools=("tools/helper",)),
    module=(Module("low", ("low.py",)), Module("high", ("high.py",), uses=("low",))),
)


def python(text: str, path: str = "core/low.py") -> PythonFile:
    """A Python file from an indented text."""
    return PythonFile(path, dedent(text).lstrip("\n"))


def sources(**texts: str) -> Tree:
    """A tree of core files, each by its stem."""
    return Tree(source=[python(text, f"core/{stem}.py") for stem, text in texts.items()])


def one_test(text: str) -> Tree:
    """A tree of one test file."""
    return Tree(tests=[python(text, "tests/test_low.py")])


def page(text: str, path: str = "docs/Page.md") -> TextFile:
    """A text file."""
    return TextFile(path, text)


def limited(**changes: int) -> Config:
    """The config with other limits."""
    return dataclasses.replace(CONFIG, limits=dataclasses.replace(LIMITS, **changes))
