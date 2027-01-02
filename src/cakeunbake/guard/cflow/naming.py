"""How the code of a tree names the globals, functions and parameters of a pool."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping

from cakeunbake.guard.cflow.tokens import Cursor, Unfollowed

_PARAMETER = re.compile(r"(?P<key>.+)\((?P<place>\d+)\)")
COMMA = frozenset({","})


class Once[K, V]:
    """Works out each answer once, a refusal too."""

    def __init__(self, work: Callable[[K], V]) -> None:
        self._work = work
        self._known: dict[K, V] = {}
        self._refused: dict[K, str] = {}

    def get(self, key: K) -> V:
        """The answer, or `Unfollowed` with the reason."""
        if key in self._refused:
            raise Unfollowed(self._refused[key])
        if key not in self._known:
            try:
                self._known[key] = self._work(key)
            except Unfollowed as why:
                self._refused[key] = str(why)
                raise
        return self._known[key]


def plain(key: str) -> str:
    """The name of a function without the file of a `static` one."""
    return key.rsplit(":", 1)[-1]


def word_of(name: str) -> str:
    """The word that stands for a global in code."""
    return name.lstrip("&").partition("@")[0]


def is_parameter(name: str) -> bool:
    """True for the symbol of a parameter, and false for that of a global or an array."""
    return _PARAMETER.fullmatch(name) is not None


def parameters(pool: frozenset[str]) -> frozenset[str]:
    """The parameters among the names of a pool."""
    return frozenset(name for name in pool if _PARAMETER.fullmatch(name))


def parameter_of(name: str) -> tuple[str, int]:
    """The function and the number of a parameter."""
    found = _PARAMETER.fullmatch(name)
    if found is None:
        raise Unfollowed(f"{name} is no parameter")
    return found.group("key"), int(found.group("place"))


def calls(text: list[str], name: str) -> Iterator[list[list[str]]]:
    """The arguments of each call of a function in a body. Its own header is none."""
    for at in range(text.index("{") if "{" in text else len(text), len(text) - 1):
        if text[at] == name and text[at + 1] == "(":
            inner = Cursor(Cursor(text[at + 1 :]).group())
            out = []
            while inner.peek():
                out.append(inner.until(COMMA))
                inner.accept(",")
            yield out


def outside(text: list[str], roots: Mapping[str, int]) -> Iterator[str]:
    """The words of a body but for the arguments that start a pool."""
    skipped: set[int] = set()
    for at, word in enumerate(text[:-1]):
        if word in roots and text[at + 1] == "(":
            cursor = Cursor(text)
            cursor.at = at + 2
            for _ in range(roots[word]):
                cursor.until(COMMA)
                cursor.accept(",")
            start = cursor.at
            cursor.until(frozenset({",", ")"}))
            skipped |= set(range(start, cursor.at))
    return (word for at, word in enumerate(text) if at not in skipped)
