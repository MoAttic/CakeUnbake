"""The tokens of stripped C code."""

from __future__ import annotations

import re
import sys

_TOKEN = re.compile(
    r"""[A-Za-z_]\w*"""
    r"""|0[xX][0-9a-fA-F]+[uUlL]*|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?[uUlLfF]*"""
    r"""|"[^"]*"|'[^']*'"""
    r"""|->|\+\+|--|<<=|>>=|\.\.\.|[-+*/%&|^<>=!]=|&&|\|\||<<|>>|\S"""
)
_SHOWN = 4
_CLOSES = {"(": ")", "[": "]", "{": "}"}


class Unfollowed(Exception):
    """C code that this reader cannot follow. What it does to a pointer is then not known."""


class Cursor:
    """A place in a list of tokens."""

    def __init__(self, tokens: list[str]) -> None:
        self.tokens = tokens
        self.at = 0

    def peek(self, ahead: int = 0) -> str:
        """The token `ahead` of the place, or an empty string past the end."""
        at = self.at + ahead
        return self.tokens[at] if at < len(self.tokens) else ""

    def take(self) -> str:
        """The next token, and move past it."""
        token = self.peek()
        if not token:
            raise Unfollowed("the code ends early")
        self.at += 1
        return token

    def accept(self, token: str) -> bool:
        """Move past the next token when it is this one."""
        found = self.peek() == token
        self.at += found
        return found

    def expect(self, token: str) -> None:
        """Move past this token, or fail."""
        if not self.accept(token):
            before = " ".join(self.tokens[max(0, self.at - _SHOWN) : self.at])
            raise Unfollowed(f"{token} is missing between {before} and {self.peek() or 'the end'}")

    def group(self) -> list[str]:
        """The tokens inside the bracket at the place, and move past its end."""
        opened = self.take()
        closed = _CLOSES[opened]
        start, level = self.at, 1
        while level:
            token = self.take()
            level += (token == opened) - (token == closed)
        return self.tokens[start : self.at - 1]

    def until(self, stops: frozenset[str]) -> list[str]:
        """The tokens up to one of these outside every bracket. The stop itself is left."""
        start = self.at
        while (token := self.peek()) and token not in stops:
            if token in _CLOSES:
                self.group()
            else:
                self.at += 1
        return self.tokens[start : self.at]


def tokenize(code: str) -> list[str]:
    """The tokens of code that holds no comment and no directive."""
    return [sys.intern(word) for word in _TOKEN.findall(code)]
