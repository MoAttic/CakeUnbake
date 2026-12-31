"""The tokens of stripped C code, and one text for each way its preprocessor conditionals can go."""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field

from cakeunbake.guard.fields import DIRECTIVE, blank

_TOKEN = re.compile(
    r"""[A-Za-z_]\w*"""
    r"""|0[xX][0-9a-fA-F]+[uUlL]*|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?[uUlLfF]*"""
    r"""|"[^"]*"|'[^']*'"""
    r"""|->|\+\+|--|<<=|>>=|\.\.\.|[-+*/%&|^<>=!]=|&&|\|\||<<|>>|\S"""
)
_WORD = re.compile(r"[ \t]*#[ \t]*(\w+)")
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
            raise Unfollowed(f"{token} is missing before {self.peek() or 'the end'}")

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


@dataclass
class _Group:
    """One `#if` group: the branch it stands in, and the choices that lead to each branch it has."""

    number: int
    branch: int = 0
    last: bool = False
    around: tuple[tuple[int, int], ...] = ()


@dataclass
class _Branches:
    """The text of a piece of code cut at its directives, each part with the branches around it."""

    parts: list[tuple[str, tuple[tuple[int, int], ...]]] = field(default_factory=list)
    choices: set[tuple[tuple[int, int], ...]] = field(default_factory=set)
    sizes: dict[int, int] = field(default_factory=dict)

    def enter(self, group: _Group) -> tuple[tuple[int, int], ...]:
        self.sizes[group.number] = group.branch + 1
        path = (*group.around, (group.number, group.branch))
        self.choices.add(path)
        return path


def _cut(code: str) -> _Branches:
    out = _Branches()
    stack: list[_Group] = []
    path: tuple[tuple[int, int], ...] = ()
    start = 0
    count = 0
    for directive in DIRECTIVE.finditer(code):
        out.parts.append((code[start : directive.start()], path))
        start = directive.end()
        found = _WORD.match(directive.group(0))
        word = found.group(1) if found else ""
        out.parts.append((blank(directive), ()))
        if word.startswith("if"):
            stack.append(_Group(count, around=path))
            count += 1
            path = out.enter(stack[-1])
        elif word.startswith("el") and stack:
            stack[-1].branch += 1
            stack[-1].last = word == "else"
            path = out.enter(stack[-1])
        elif word == "endif" and stack:
            done = stack.pop()
            path = done.around
            if not done.last:
                done.branch += 1
                out.enter(done)
    out.parts.append((code[start:], path))
    return out


def variants(code: str) -> Iterator[str]:
    """The code once for each choice of its conditionals, until every branch stands in one of the texts."""
    if "#" not in code:
        yield code
        return
    cut = _cut(code)
    open_paths = sorted(cut.choices)
    turn = 0
    while open_paths or not turn:
        chosen = dict(open_paths[0]) if open_paths else {}
        for number, size in cut.sizes.items():
            chosen.setdefault(number, min(turn, size - 1))
        yield "".join(t if all(chosen[g] == b for g, b in p) else _blanked(t) for t, p in cut.parts)
        open_paths = [p for p in open_paths if any(chosen[g] != b for g, b in p)]
        turn += 1


def _blanked(text: str) -> str:
    return re.sub(r"[^\n]", " ", text)
