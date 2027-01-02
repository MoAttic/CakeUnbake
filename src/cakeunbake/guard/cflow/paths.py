"""Follows each path through a small function, with a symbol for everything that is not known.

It reads straight code with `if` and `switch`. A loop, a jump or a local that outlives the call is not followed.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from cakeunbake.guard.cflow.evaluate import BREAK, RETURN, Evaluator, State
from cakeunbake.guard.cflow.sums import GIVE, Event, Facts, Sum, Trace, symbol
from cakeunbake.guard.cflow.tokens import Cursor, Unfollowed
from cakeunbake.guard.cflow.types import TypeReader
from cakeunbake.guard.cflow.world import FileNames, World

_MOST_PATHS = 256
_END = frozenset({";"})
_COLON = frozenset({":"})
_BLOCK, _IF, _SWITCH, _CASE, _DEFAULT, _PLAIN = "{", "if", "switch", "case", "default", "plain"
_LOOPS = frozenset({"for", "while", "do", "goto", "continue", "asm", "__asm__", "__asm"})


@dataclass(frozen=True)
class _Statement:
    kind: str
    tokens: list[str]
    inner: tuple[_Statement, ...] = ()


def _read(cursor: Cursor) -> _Statement:
    """The next statement."""
    word = cursor.peek()
    label = word != _DEFAULT and cursor.peek(1) == ":"
    if label or word in _LOOPS:
        raise Unfollowed(f"{word} stands in it")
    if word == _BLOCK:
        inner = Cursor(cursor.group())
        return _Statement(_BLOCK, [], tuple(_all(inner)))
    if word in (_IF, _SWITCH):
        cursor.take()
        tokens = cursor.group()
        parts = [_read(cursor)]
        if word == _IF and cursor.accept("else"):
            parts.append(_read(cursor))
        return _Statement(word, tokens, tuple(parts))
    if word in (_CASE, _DEFAULT):
        cursor.take()
        tokens = cursor.until(_COLON)
        cursor.expect(":")
        return _Statement(word, tokens)
    if word in (BREAK, RETURN):
        cursor.take()
    tokens = cursor.until(_END)
    cursor.expect(";")
    return _Statement(word if word in (BREAK, RETURN) else _PLAIN, tokens)


def _all(cursor: Cursor) -> list[_Statement]:
    out = []
    while cursor.peek():
        out.append(_read(cursor))
    return out


class Paths:
    """The paths through the functions of one tree."""

    def __init__(self, world: World, names: Mapping[str, FileNames], facts: Facts) -> None:
        self._world = world
        self._names = names
        self._facts = facts

    def value(self, path: str, tokens: list[str]) -> Sum:
        """The value of an expression in a file, outside every function."""
        state = State()
        cursor = Cursor(tokens)
        value = Evaluator(self._world, self._names[path], self._facts, state).whole(cursor)
        if state.events or cursor.peek():
            raise Unfollowed("a value does more than stand for an address")
        return value

    def run(self, key: str, path: str, numbers: Mapping[int, int]) -> list[Trace]:
        """What each path through a function does. `numbers` gives the arguments that are known."""
        out: list[Trace] = []
        for tokens in self._world.texts.get(key, []):
            cursor = Cursor(tokens)
            reader = TypeReader(self._world.types)
            declared = reader.declarator(cursor, reader.specifier(cursor))
            state = State()
            for place, name in enumerate(declared.params):
                kind = declared.type.params[place]
                given = symbol(parameter(key, place))
                if kind.points:
                    self._facts.pointers.add(parameter(key, place))
                state.locals[name] = (kind, Sum(number=numbers[place]) if place in numbers else given)
            body = _Statement(_BLOCK, [], tuple(_all(Cursor(cursor.group()))))
            out += [one.events for one in self._run(body, state, path)]
        return out

    def _run(self, one: _Statement, state: State, path: str) -> list[State]:
        """Every way that a statement can go on."""
        if state.ended:
            return [state]
        if one.kind == _BLOCK:
            return self._run_all(one.inner, state, path)
        if one.kind in (_CASE, _DEFAULT):
            return [state]
        reader = Evaluator(self._world, self._names[path], self._facts, state)
        cursor = Cursor(one.tokens)
        if one.kind == _PLAIN:
            reader.plain(cursor)
        elif one.kind in (BREAK, RETURN):
            if one.tokens:
                state.events.append(Event(GIVE, reader.whole(cursor)))
            state.ended = one.kind
        else:
            known = reader.whole(cursor)
            branch = self._if if one.kind == _IF else self._switch
            return branch(one, known, state, path)
        if cursor.peek():
            raise Unfollowed(f"{cursor.peek()} stands after a statement")
        return [state]

    def _run_all(self, statements: tuple[_Statement, ...], state: State, path: str) -> list[State]:
        states = [state]
        for one in statements:
            states = [after for before in states for after in self._run(one, before, path)]
            if len(states) > _MOST_PATHS:
                raise Unfollowed("it has more paths than can be followed")
        return states

    def _if(self, one: _Statement, known: Sum, state: State, path: str) -> list[State]:
        then, *other = one.inner
        out: list[State] = []
        if known.terms or known.number:
            out += self._run(then, state.copy(), path)
        if known.terms or not known.number:
            out += self._run(other[0], state.copy(), path) if other else [state]
        return out

    def _switch(self, one: _Statement, known: Sum, state: State, path: str) -> list[State]:
        """Start at each label that the value may have."""
        body = one.inner[0].inner
        starts: list[int] = []
        other = len(body)
        sure = False
        for at, label in enumerate(body):
            if label.kind == _DEFAULT:
                other = at
            elif label.kind == _CASE:
                apart = self.value(path, label.tokens).plus(known, -1)
                sure = sure or apart == Sum()
                starts += [at] if apart.terms or not apart.number else []
        out = [end for at in starts + ([] if sure else [other]) for end in self._run_all(body[at:], state.copy(), path)]
        for end in out:
            end.ended = "" if end.ended == BREAK else end.ended
        return out


def parameter(key: str, place: int) -> str:
    """The symbol of a parameter of a function."""
    return f"{key}({place})"
