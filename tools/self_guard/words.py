"""The word rules: no marker of unfinished work in any file, and no filler word in an error message."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator

from self_guard.config import Config
from self_guard.finding import Finding
from self_guard.source import PythonFile, TextFile, Tree, dotted


def marker_findings(files: list[TextFile], markers: tuple[str, ...]) -> list[Finding]:
    """Lines with a marker as a whole word in capitals."""
    pattern = re.compile(rf"\b(?:{'|'.join(map(re.escape, markers))})\b")
    return [
        Finding(file.path, number, "text.marker", f"{found[0]} marks unfinished work, finish it or open an issue")
        for file in files
        for number, line in enumerate(file.lines, 1)
        if (found := pattern.search(line))
    ]


def _messages(file: PythonFile, calls: tuple[str, ...]) -> Iterator[ast.Constant]:
    """The texts inside a `raise` and inside each call the config names."""
    for node in ast.walk(file.tree):
        is_message_call = isinstance(node, ast.Call) and dotted(node.func).rpartition(".")[2] in calls
        if isinstance(node, ast.Raise) or is_message_call:
            for one in ast.walk(node):
                if isinstance(one, ast.Constant) and isinstance(one.value, str):
                    yield one


def error_findings(file: PythonFile, words: tuple[str, ...], calls: tuple[str, ...]) -> list[Finding]:
    """Error messages with a filler word."""
    pattern = re.compile(rf"\b(?:{'|'.join(map(re.escape, words))})\b", re.IGNORECASE)
    found = {(one.lineno, hit[0]) for one in _messages(file, calls) if (hit := pattern.search(str(one.value)))}
    return [
        Finding(file.path, line, "text.error-word", f"an error message says {word!r}, name the cause instead")
        for line, word in sorted(found)
    ]


def check(tree: Tree, config: Config) -> list[Finding]:
    """The marker rule over every file and the error rule over the sources."""
    words = config.words
    out = marker_findings([*tree.python, *tree.text, *tree.docs, *tree.manifests], words.markers)
    return out + [one for file in tree.source for one in error_findings(file, words.errors, words.message_calls)]
