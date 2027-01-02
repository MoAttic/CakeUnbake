"""Which functions of a tree nothing names, beyond their own definition and prototypes."""

from __future__ import annotations

import re
from collections.abc import Sequence

from cakeunbake.guard.fields import DIRECTIVE, blank

_LEXEME = re.compile(r"""//[^\n]*|/\*.*?\*/|(?P<literal>"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')""", re.S)
_BEFORE_NAME = re.compile(r"(?:(?P<word>[A-Za-z_]\w*)|\*)\s*\Z")
_NO_TYPE = frozenset({"return", "else", "do", "sizeof", "case", "goto"})
"""Words that may stand before a call, and so do not open a declaration."""


class _File:
    """One C file with its comments, strings and preprocessor lines told apart from its code."""

    def __init__(self, text: str) -> None:
        self.literals = [m.group("literal") for m in _LEXEME.finditer(text) if m.group("literal")]
        bare = _LEXEME.sub(blank, text)
        self.directives = [m.group(0) for m in DIRECTIVE.finditer(bare)]
        self.code = DIRECTIVE.sub(blank, bare)

    def names(self, word: re.Pattern[str]) -> bool:
        """True when a string, a preprocessor line or any code but a declaration holds the word."""
        if any(word.search(one) for one in (*self.literals, *self.directives)):
            return True
        return any(not self._declares(found) for found in word.finditer(self.code))

    def _declares(self, found: re.Match[str]) -> bool:
        """True for the name in a definition or a prototype that stands outside every brace."""
        before = self.code[: found.start()]
        if before.count("{") != before.count("}") or not self.code[found.end() :].lstrip().startswith("("):
            return False
        statement = before[max(before.rfind(mark) for mark in ";{}") + 1 :]
        last = _BEFORE_NAME.search(statement)
        return "=" not in statement and last is not None and last.group("word") not in _NO_TYPE


class Mentions:
    """Answers whether anything in a tree names a function.

    `sources` is the text of each C file, `assembly` of each other source, and `lost` the words of the code that
    could not be followed, where a macro may have put a name together.
    """

    def __init__(self, sources: Sequence[str], assembly: Sequence[str], lost: Sequence[frozenset[str]]) -> None:
        self._sources = list(sources)
        self._assembly = list(assembly)
        self._lost = lost
        self._files: dict[int, _File] = {}

    def names(self, name: str) -> bool:
        """True when any file holds the name other than in a definition or a prototype."""
        word = re.compile(rf"\b{re.escape(name)}\b")
        if any(name in words for words in self._lost) or any(word.search(text) for text in self._assembly):
            return True
        return any(name in text and self._file(at).names(word) for at, text in enumerate(self._sources))

    def _file(self, at: int) -> _File:
        if at not in self._files:
            self._files[at] = _File(self._sources[at])
        return self._files[at]
