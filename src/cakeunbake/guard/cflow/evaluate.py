"""Works out C expressions on symbols, and writes down what they do to globals and memory."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from cakeunbake.guard.cflow.expressions import LEVELS, NO_VALUE, constant
from cakeunbake.guard.cflow.graph import Key
from cakeunbake.guard.cflow.sums import CALL, KEEP, PASS, STORE, TOUCH, ZERO, Event, Facts, Sum, later, symbol
from cakeunbake.guard.cflow.tokens import Cursor, Unfollowed
from cakeunbake.guard.cflow.types import BYTE, FLOAT, FUNCTION, INT, NOTHING, POINTER, VOID, CType, TypeReader
from cakeunbake.guard.cflow.world import FileNames, World

BREAK, RETURN = "break", "return"
_LOCAL, _GLOBAL, _MEMORY = "local", "global", "memory"
_PREFIXES = frozenset({"++", "--", "+", "-", "~", "!", "*", "&"})
_WORD = 1 << 32
_ADDRESS_BYTES = 4


@dataclass
class State:
    """One path so far: its locals, the globals it knows, what it did and how it ended."""

    locals: dict[str, tuple[CType, Sum]] = field(default_factory=dict)
    globals: dict[str, Sum] = field(default_factory=dict)
    epoch: int = 0
    events: list[Event] = field(default_factory=list)
    ended: str = ""

    def copy(self) -> State:
        """The same path, to go on another way."""
        return State(dict(self.locals), dict(self.globals), self.epoch, list(self.events), self.ended)


@dataclass(frozen=True)
class Item:
    """What an expression stands for: a value, or a place with its name or its address and size."""

    type: CType
    value: Sum = ZERO
    place: str = ""
    name: str = ""
    size: Sum = ZERO


class Evaluator:
    """Reads the expressions of one path."""

    def __init__(self, world: World, names: FileNames, facts: Facts, state: State) -> None:
        self._world = world
        self._names = names
        self._facts = facts
        self._state = state
        self._types = TypeReader(world.types)

    def whole(self, cursor: Cursor) -> Sum:
        """The value of a whole expression."""
        value = self._load(self._assignment(cursor))
        while cursor.accept(","):
            value = self._load(self._assignment(cursor))
        return value.value

    def plain(self, cursor: Cursor) -> None:
        """A declaration or an expression that stands alone."""
        word = cursor.peek()
        if not word:
            return
        if word in self._state.locals or not self._world.types.starts_type(word):
            self.whole(cursor)
            return
        if {"static", "extern"} & set(cursor.tokens):
            raise Unfollowed("it declares a name that outlives the call")
        base = self._types.specifier(cursor)
        while cursor.peek():
            one = self._types.declarator(cursor, base)
            if one.name in self._state.locals or one.type.base == FUNCTION:
                raise Unfollowed(f"{one.name} is declared twice")
            here = symbol(f"&local {one.name}") if one.type.is_array or one.type.is_record else self._facts.unknown()
            self._state.locals[one.name] = (one.type, here)
            if cursor.accept("="):
                self._store(Item(one.type, place=_LOCAL, name=one.name), self._load(self._assignment(cursor)))
            if cursor.peek():
                cursor.expect(",")

    # Places.

    def _load(self, item: Item) -> Item:
        """The value that a place holds."""
        if item.place == _LOCAL:
            return Item(item.type, self._state.locals[item.name][1])
        if item.place == _GLOBAL:
            return Item(item.type, self._global(item.name))
        if item.place == _MEMORY:
            self._state.events.append(Event(TOUCH, item.value, before=item.size))
            return Item(item.type, self._facts.unknown())
        return replace(item, type=item.type.decayed())

    def _global(self, name: str) -> Sum:
        return self._state.globals.get(name) or later(name, self._state.epoch)

    def _store(self, item: Item, given: Item) -> None:
        if item.type.is_record or item.type.is_array:
            raise Unfollowed("it copies a whole object")
        value = given.value
        if value.terms and not item.type.points and item.type.base in (BYTE, FLOAT):
            value = self._facts.unknown(value)
        if item.place == _LOCAL:
            self._state.locals[item.name] = (item.type, value)
        elif item.place == _GLOBAL:
            self._state.events.append(Event(STORE, value, item.name, self._global(item.name)))
            self._state.globals[item.name] = value
        elif item.place == _MEMORY:
            self._state.events += [Event(TOUCH, item.value, before=item.size), Event(KEEP, value)]
        else:
            raise Unfollowed("it stores to what is no place")

    def _memory(self, pointer: Item) -> Item:
        """What a pointer points at."""
        if not pointer.type.points or pointer.type.base == FUNCTION:
            raise Unfollowed("a number is read through")
        kind = pointer.type.target()
        if kind.is_array:
            return Item(kind, pointer.value)
        return Item(kind, pointer.value, _MEMORY, size=self._size(kind))

    def _size(self, kind: CType) -> Sum:
        """The bytes of a type, as far as its name tells them."""
        if kind.is_array:
            count = kind.steps[0]
            known = isinstance(count, int) and count > 0
            return self._times(Sum(number=int(count)), self._size(kind.target())) if known else self._facts.unknown()
        if kind.points:
            return Sum(number=_ADDRESS_BYTES)
        if kind.base in (BYTE, VOID):
            return Sum(number=1)
        if not kind.is_record:
            return self._facts.unknown(low=1)
        name = f"sizeof {kind.base}"
        self._facts.bounds[name] = (1, None)
        return symbol(name)

    # Expressions.

    def _assignment(self, cursor: Cursor) -> Item:
        left = self._binary(cursor, 0)
        operator = cursor.peek()
        if operator == "?":
            raise Unfollowed("it chooses a value inside an expression")
        if operator[-1:] != "=" or operator in NO_VALUE:
            return left
        cursor.take()
        right = self._load(self._assignment(cursor))
        if operator != "=":
            right = self._arithmetic(self._load(left), right, operator[:-1])
        self._store(left, right)
        return self._load(left) if left.place != _MEMORY else right

    def _binary(self, cursor: Cursor, level: int) -> Item:
        if level == len(LEVELS):
            return self._unary(cursor)
        item = self._binary(cursor, level + 1)
        while cursor.peek() in LEVELS[level]:
            operator = cursor.take()
            left = self._load(item)
            before = (len(self._state.events), dict(self._state.locals))
            right = self._load(self._binary(cursor, level + 1))
            acts = any(one.kind != TOUCH for one in self._state.events[before[0] :])
            changed = acts or before[1] != self._state.locals
            if changed and operator in ("&&", "||"):
                raise Unfollowed(f"it does something after {operator}")
            if operator in NO_VALUE:
                item = Item(NOTHING, self._facts.unknown(low=0, high=1))
            else:
                item = self._arithmetic(left, right, operator)
        return item

    def _arithmetic(self, left: Item, right: Item, operator: str) -> Item:
        if operator == "+" and right.type.points:
            left, right = right, left
        if operator in ("+", "-"):
            step = right.value
            if left.type.points and not right.type.points:
                step = self._times(step, self._size(left.type.target()))
            apart = left.value.plus(step, 1 if operator == "+" else -1)
            if not right.type.points:
                return Item(left.type, apart)
            return Item(NOTHING, apart if right.type.target().base in (BYTE, VOID) else self._facts.unknown(apart))
        if operator == "*":
            return Item(NOTHING, self._times(left.value, right.value))
        if operator == "&":
            return Item(NOTHING, self._masked(left.value, right.value))
        return Item(NOTHING, self._facts.unknown(left.value, right.value))

    def _times(self, one: Sum, other: Sum) -> Sum:
        if one.terms and other.terms:
            return self._facts.unknown(one, other)
        return one.scaled(other.number) if one.terms else other.scaled(one.number)

    def _masked(self, one: Sum, other: Sum) -> Sum:
        """A number without its low bits is at most those bits smaller."""
        value, mask = (other, one) if other.terms else (one, other)
        low = -mask.number % _WORD
        if mask.terms or not low or low & (low - 1):
            return self._facts.unknown(one, other)
        return value.plus(self._facts.unknown(low=0, high=low - 1), -1)

    def _unary(self, cursor: Cursor) -> Item:
        word = cursor.peek()
        if word == "sizeof":
            cursor.take()
            return Item(NOTHING, self._sizeof(cursor))
        if word in _PREFIXES:
            cursor.take()
            return self._prefixed(word, self._unary(cursor))
        if word == "(" and self._is_type(cursor.peek(1)):
            kind = self._types.type_name(Cursor(cursor.group()))
            value = self._load(self._unary(cursor)).value
            narrow = value.terms and not kind.points and kind.base in (BYTE, FLOAT)
            return Item(kind, self._facts.unknown(value) if narrow else value)
        return self._postfix(cursor, self._primary(cursor))

    def _prefixed(self, word: str, item: Item) -> Item:
        if word in ("++", "--"):
            return self._bump(item, word)
        if word == "&":
            return self._address(item)
        loaded = self._load(item)
        if word == "*":
            return self._memory(loaded)
        value = loaded.value
        if word in ("+", "-"):
            return Item(NOTHING, value.scaled(1 if word == "+" else -1))
        known = word == "~" and not value.terms
        return Item(NOTHING, Sum(number=~value.number) if known else self._facts.unknown(value))

    def _is_type(self, word: str) -> bool:
        return word not in self._state.locals and self._world.types.starts_type(word)

    def _bump(self, item: Item, word: str) -> Item:
        self._store(item, self._arithmetic(self._load(item), Item(NOTHING, Sum(number=1)), word[0]))
        return self._load(item)

    def _address(self, item: Item) -> Item:
        if item.place in (_LOCAL, _GLOBAL):
            raise Unfollowed(f"it takes the address of {item.name}")
        return Item(item.type.pointer(), item.value)

    def _sizeof(self, cursor: Cursor) -> Sum:
        if cursor.peek() == "(" and self._is_type(cursor.peek(1)):
            return self._size(self._types.type_name(Cursor(cursor.group())))
        aside = Evaluator(self._world, self._names, self._facts, self._state.copy())
        return self._size(aside._unary(cursor).type)

    def _primary(self, cursor: Cursor) -> Item:
        word = cursor.peek()
        if word == "(":
            inner = Cursor(cursor.group())
            item = self._assignment(inner)
            if inner.peek():
                raise Unfollowed(f"{inner.peek()} stands in an expression")
            return item
        cursor.take()
        if word.isidentifier():
            return self._name(word, cursor)
        if word[:1] == '"':
            return Item(CType(BYTE, (POINTER,)), self._facts.unknown())
        value = constant(word)
        return Item(value.type, self._facts.unknown() if value.number is None else Sum(number=value.number))

    def _name(self, name: str, cursor: Cursor) -> Item:
        local = self._state.locals.get(name)
        if local is not None:
            kind, value = local
            if kind.is_record:
                return Item(kind, value, _MEMORY, size=self._size(kind))
            return Item(kind, value) if kind.is_array else Item(kind, place=_LOCAL, name=name)
        found = self._names.get(name)
        if found is not None:
            return self._shared(identity(self._world.graph.keys[found[0]]), found[1])
        function = self._names.functions.get(name) or self._world.functions.get(name)
        if cursor.peek() == "(":
            result = function.type.result if function else None
            return self._call(function.key if function else name, result or CType(INT), cursor)
        if function is not None:
            raise Unfollowed(f"it takes the address of {name}")
        return Item(NOTHING, self._facts.unknown())

    def _shared(self, name: str, kind: CType) -> Item:
        """A global. An array or a struct stands for its address."""
        if kind.is_array or kind.is_record:
            self._facts.pointers.add(f"&{name}")
            place = "" if kind.is_array else _MEMORY
            return Item(kind, symbol(f"&{name}"), place, size=Sum() if kind.is_array else self._size(kind))
        if kind.points:
            self._facts.pointers.add(name)
        return Item(kind, place=_GLOBAL, name=name)

    def _call(self, key: str, result: CType, cursor: Cursor) -> Item:
        """A call may change every global, and what it gives is made from what it takes."""
        inner = Cursor(cursor.group())
        given: list[Sum] = []
        while inner.peek():
            given.append(self._load(self._assignment(inner)).value)
            if inner.peek():
                inner.expect(",")
        self._state.events += [Event(PASS, value, key, place=place) for place, value in enumerate(given)]
        self._state.events.append(Event(CALL, name=key))
        self._state.globals.clear()
        self._state.epoch = self._facts.fresh()
        return Item(result, self._facts.unknown(*given))

    def _postfix(self, cursor: Cursor, item: Item) -> Item:
        while word := cursor.peek():
            if word == "[":
                index = Cursor(cursor.group())
                step = Item(NOTHING, self._load(self._assignment(index)).value)
                item = self._memory(self._arithmetic(self._load(item), step, "+"))
            elif word in (".", "->"):
                cursor.take()
                item = self._member(item if word == "." else self._memory(self._load(item)), cursor.take())
            elif word in ("++", "--"):
                cursor.take()
                old = self._load(item)
                self._bump(item, word)
                item = old
            elif word == "(":
                raise Unfollowed("it calls through a pointer")
            else:
                break
        return item

    def _member(self, item: Item, name: str) -> Item:
        """A field of a struct in memory. It counts as the whole struct."""
        found = self._world.types.member(item.type.base, name)
        if found is None or item.place != _MEMORY:
            raise Unfollowed(f"{item.type.base} has no field {name}")
        kind = found[1]
        return Item(kind, self._facts.unknown(item.value)) if kind.is_array else replace(item, type=kind)


def identity(key: Key) -> str:
    """The name of a global, with the file of a `static` one. Two types that files give it are one global."""
    _, name, *more = key
    return f"{name}@{more[0]}" if more and not more[0].startswith("as ") else name
