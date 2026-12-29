"""The boundary to the games: no file names a game, and no code names a feature that one game has.

The config holds each word as `length:digest`, the length of the word and the first 16 digits of its SHA-256, so the
repository can refuse a name without writing it. `python -m self_guard --digest <word>` prints the entry of a word.
"""

from __future__ import annotations

import ast
import hashlib
import re
from collections.abc import Iterator

from self_guard.config import Config
from self_guard.finding import Finding, GuardError
from self_guard.source import PythonFile, TextFile, Tree

DIGITS = 16
LONGEST_JOIN = 3
WORD = re.compile(r"[a-z0-9]+")
PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
ENTRY = re.compile(rf"(\d+):([0-9a-f]{{{DIGITS}}})")


def digest(word: str) -> str:
    """The config entry of a word. Letter case and every other character are dropped."""
    plain = "".join(WORD.findall(word.lower()))
    return f"{len(plain)}:{hashlib.sha256(plain.encode()).hexdigest()[:DIGITS]}"


class Lexicon:
    """The refused words. A word that was read once is not hashed again."""

    def __init__(self, entries: tuple[str, ...]) -> None:
        for entry in entries:
            if not ENTRY.fullmatch(entry):
                raise GuardError(f"{entry} is not `length:digest` of a word")
        self._entries = frozenset(entries)
        self._lengths = sorted({int(entry.partition(":")[0]) for entry in entries})
        self._known: dict[str, bool] = {}
        self._inside: dict[str, str] = {}

    def holds(self, word: str) -> bool:
        """True when the word is refused."""
        if len(word) not in self._lengths:
            return False
        if word not in self._known:
            self._known[word] = digest(word) in self._entries
        return self._known[word]

    def inside(self, word: str) -> str:
        """The refused word that a word holds, joined to other letters or not, or an empty text."""
        if word not in self._inside:
            pieces = (word[at : at + size] for size in self._lengths for at in range(len(word) - size + 1))
            self._inside[word] = next((piece for piece in pieces if self.holds(piece)), "")
        return self._inside[word]

    def joined(self, words: list[str]) -> str:
        """The refused word that up to three neighbours spell together, or an empty text."""
        for at in range(len(words)):
            for size in range(1, LONGEST_JOIN + 1):
                if self.holds("".join(words[at : at + size])):
                    return "".join(words[at : at + size])
        return ""


def _name_in(text: str, lexicon: Lexicon) -> str:
    words = WORD.findall(text.lower())
    return next(filter(None, map(lexicon.inside, words)), "") or lexicon.joined(words)


def name_findings(files: list[TextFile], lexicon: Lexicon) -> list[Finding]:
    """Lines and paths that name a game."""
    out: list[Finding] = []
    for file in files:
        for number, line in enumerate([file.path, *file.lines]):
            name = _name_in(line, lexicon)
            if name:
                message = f"{name} is the name of a game, write a neutral example"
                out.append(Finding(file.path, max(number, 1), "boundary.game-name", message))
    return out


def _words(node: ast.AST) -> Iterator[str]:
    """The identifiers and the text a node itself holds."""
    for field in ("id", "name", "attr", "arg", "asname", "module", "value"):
        value = getattr(node, field, None)
        if isinstance(value, str):
            yield value


def feature_findings(files: list[PythonFile], lexicon: Lexicon) -> list[Finding]:
    """Paths, identifiers and strings that name a feature of one game. Comments and docstrings are left alone."""
    out: list[Finding] = []
    for file in files:
        found = {file.path: 1}
        for node in ast.walk(file.tree):
            if id(node) not in file.docstrings:
                found |= {word: getattr(node, "lineno", 1) for word in _words(node) if word not in found}
        for word, line in found.items():
            feature = lexicon.joined([part.lower() for part in PART.findall(word)])
            if feature:
                message = f"{feature} is a feature of one game, it belongs in that game"
                out.append(Finding(file.path, line, "boundary.game-feature", message))
    return out


def check(tree: Tree, config: Config) -> list[Finding]:
    """Both boundary rules."""
    everything = [*tree.python, *tree.text, *tree.docs, *tree.manifests]
    names = name_findings(everything, Lexicon(config.words.game_names))
    return names + feature_findings(tree.python, Lexicon(config.words.game_features))
