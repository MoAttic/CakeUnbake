"""The test rules: a test always runs, never sleeps, opens no socket and reads no environment."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from typing import NamedTuple

from self_guard.config import Config
from self_guard.effects import environment_findings
from self_guard.finding import Finding
from self_guard.source import PythonFile, Tree, dotted

ESCAPES = frozenset({"skip", "skipif", "skipIf", "skipUnless", "xfail", "importorskip", "SkipTest", "expectedFailure"})
TEST_MODULES = frozenset({"pytest", "unittest"})
SLEEPERS = frozenset({"time", "asyncio"})


class Use(NamedTuple):
    """A name a file takes from a module: `sleep` of `time`, by an import or by a dotted use."""

    module: str
    name: str
    line: int


def _uses(file: PythonFile) -> Iterator[Use]:
    for node in ast.walk(file.tree):
        if isinstance(node, ast.Attribute) and (chain := dotted(node)):
            yield Use(chain.partition(".")[0], node.attr, node.lineno)
        elif isinstance(node, ast.Import):
            yield from (Use(one.name, "", node.lineno) for one in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield from (Use(node.module, one.name, node.lineno) for one in node.names)


def _is_socket(use: Use, modules: tuple[str, ...]) -> bool:
    return use.module in modules or f"{use.module}.{use.name}" in modules


def use_findings(file: PythonFile, socket_modules: tuple[str, ...]) -> list[Finding]:
    """Names that let a test skip, sleep or reach the network."""
    out: set[Finding] = set()
    for use in _uses(file):
        if use.module in TEST_MODULES and use.name in ESCAPES:
            out.add(Finding(file.path, use.line, "test.escape", f"{use.name} lets a test pass without a run"))
        elif use.module in SLEEPERS and use.name == "sleep":
            out.add(Finding(file.path, use.line, "test.sleep", "a test never sleeps, pass a clock"))
        elif _is_socket(use, socket_modules):
            out.add(Finding(file.path, use.line, "test.socket", f"{use.module} opens a real socket, use a fake"))
    return sorted(out)


def check(tree: Tree, config: Config) -> list[Finding]:
    """The test rules over the tests."""
    out: list[Finding] = []
    for file in tree.tests:
        out += use_findings(file, config.effects.socket_modules)
        out += environment_findings(file, "test.env-read")
    return out
