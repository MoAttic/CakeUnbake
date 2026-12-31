"""Reads C expressions and writes down every copy, cast and step of a pointer in them."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from cakeunbake.guard.cflow.graph import Graph
from cakeunbake.guard.cflow.tokens import Cursor, Unfollowed
from cakeunbake.guard.cflow.types import (
    BYTE,
    FLOAT,
    FUNCTION,
    INT,
    NOTHING,
    POINTER,
    UNKNOWN,
    VOID,
    CType,
    TypeReader,
    TypeTable,
)

_LEVELS = (
    ("||",), ("&&",), ("|",), ("^",), ("&",), ("==", "!="), ("<", ">", "<=", ">="), ("<<", ">>"), ("+", "-"),
    ("*", "/", "%"),
)  # fmt: skip
_LEVEL = {operator: level for level, operators in enumerate(_LEVELS) for operator in operators}
_NO_VALUE = frozenset({"||", "&&", "==", "!=", "<", ">", "<=", ">="})
_ASSIGN = frozenset({"=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>="})
_NUMBER = re.compile(r"(0[xX][0-9a-fA-F]+|\d+)[uUlL]*")
_COPIES = frozenset({"memcpy", "__builtin_memcpy", "memmove", "__builtin_memmove", "bcopy", "_bcopy"})
_FILLS = frozenset({"memset", "__builtin_memset", "bzero", "_bzero", "__builtin_bzero"})
_ASM = frozenset({"asm", "__asm__", "__asm"})
BLOCK_COPY = 3


@dataclass(frozen=True, slots=True)
class Value:
    """What an expression gives: its type, the places its pointer came from and the place it can be stored in."""

    type: CType
    nodes: tuple[int, ...] = ()
    places: tuple[int, ...] = ()
    number: int | None = None
    size_of: CType | None = None
    function: str = ""


@dataclass(frozen=True)
class Signature:
    """A function of the tree: the name its nodes carry, its type, and whether its body is read."""

    key: str
    type: CType


@dataclass
class IndirectCall:
    """A call through a pointer: the places the pointer came from, and each argument."""

    callee: tuple[int, ...]
    arguments: list[Value]
    result: int
    at: str


@dataclass
class World:
    """What every function of the tree shares."""

    types: TypeTable
    graph: Graph = field(default_factory=Graph)
    functions: dict[str, Signature] = field(default_factory=dict)
    signatures: dict[str, Signature] = field(default_factory=dict)
    """Each function with a body by the name its nodes carry, which holds the file of a `static` one."""
    variables: dict[str, CType] = field(default_factory=dict)
    bodies: set[str] = field(default_factory=set)
    direct: set[str] = field(default_factory=set)
    taken: set[str] = field(default_factory=set)
    indirect: list[IndirectCall] = field(default_factory=list)

    def signature(self, key: str) -> Signature | None:
        """The function whose nodes carry this name."""
        return self.signatures.get(key) or self.functions.get(key)


@dataclass
class Scope:
    """The names one function or one file sees before the shared ones."""

    name: str
    at: str
    functions: Mapping[str, Signature]
    variables: Mapping[str, tuple[int, CType]]
    locals: dict[str, tuple[int, CType]] = field(default_factory=dict)


class Expressions:
    """Reads the expressions of one scope."""

    def __init__(self, world: World, scope: Scope) -> None:
        self.world = world
        self.graph = world.graph
        self.scope = scope
        self.reader = TypeReader(world.types)
        self._casts = 0

    # Copies.

    def store(self, value: Value, target: int, kind: CType) -> None:
        """Copy a value to a place of this type."""
        if value.type.is_record or kind == CType(FLOAT) or value.type == CType(FLOAT):
            return
        for node in value.nodes:
            self.graph.flow(node, target)

    def _assign(self, target: Value, value: Value) -> None:
        for place in target.places:
            self.store(value, place, target.type)

    def temporary(self, value: Value, kind: CType) -> Value:
        """The value seen as another type."""
        if not value.nodes or kind == CType(FLOAT):
            return Value(kind, number=value.number, function=value.function)
        self._casts += 1
        made = self.graph.typed(self.graph.node("cast", self.scope.name, str(self._casts)), kind)
        self.graph.where[made] = self.scope.at
        for node in value.nodes:
            self.graph.flow(node, made)
        return Value(kind, (made,), function=value.function)

    # Arithmetic.

    def arithmetic(self, left: Value, right: Value, operator: str) -> Value:
        """The result of `left operator right`, with the step it makes on a pointer."""
        if left.type.points and right.type.points:
            return Value(NOTHING)
        if right.type.points:
            left, right = right, left
        if left.type.points and not _is_raw(left.type):
            count = right.number
            if count is not None and operator == "-":
                count = -count
            self.graph.step(left.nodes, count, operator == "-", self.scope.at)
            return Value(left.type.decayed(), left.nodes)
        nodes = tuple(sorted({*left.nodes, *right.nodes}))
        if left.type == CType(FLOAT) or right.type == CType(FLOAT):
            return Value(CType(FLOAT))
        kind = left.type.decayed() if left.type.points else NOTHING
        if not nodes:
            return Value(kind, number=_fold(left.number, right.number, operator))
        self.graph.step(nodes, None, True, self.scope.at)
        return Value(kind, (self.graph.carve(nodes, self.scope.at),))

    # Grammar.

    def comma(self, cursor: Cursor) -> Value:
        """A whole expression."""
        value = self.assignment(cursor)
        while cursor.accept(","):
            value = self.assignment(cursor)
        return value

    def assignment(self, cursor: Cursor) -> Value:
        """An expression with no comma outside a bracket."""
        left = self._choice(cursor)
        operator = cursor.peek()
        if operator not in _ASSIGN:
            return left
        cursor.take()
        right = self.assignment(cursor)
        if operator != "=":
            right = self.arithmetic(left, right, operator[:-1])
        self._assign(left, right)
        return Value(left.type, left.nodes, left.places)

    def _choice(self, cursor: Cursor) -> Value:
        value = self._binary(cursor, 0)
        if not cursor.accept("?"):
            return value
        first = value if cursor.peek() == ":" else self.comma(cursor)
        cursor.expect(":")
        second = self._choice(cursor)
        kind = second.type if first.type == NOTHING and not first.nodes else first.type
        if first.type.points and second.type.points and first.type.base == VOID:
            kind = second.type
        return Value(kind, tuple(sorted({*first.nodes, *second.nodes})), function=first.function or second.function)

    def _binary(self, cursor: Cursor, level: int) -> Value:
        if level == len(_LEVELS):
            return self._unary(cursor)
        value = self._binary(cursor, level + 1)
        while _LEVEL.get(cursor.peek()) == level:
            operator = cursor.take()
            right = self._binary(cursor, level + 1)
            value = Value(NOTHING) if operator in _NO_VALUE else self.arithmetic(value, right, operator)
        return value

    def _unary(self, cursor: Cursor) -> Value:
        token = cursor.peek()
        if token in ("++", "--"):
            cursor.take()
            return self._bump(self._unary(cursor), token)
        if token in ("+", "-", "~", "!", "&", "*", "&&"):
            cursor.take()
            return self._prefixed(token, self._unary(cursor))
        if token in ("sizeof", "__alignof__", "_Alignof"):
            cursor.take()
            return self._sizeof(cursor)
        if token == "__extension__":
            cursor.take()
            return self._unary(cursor)
        if token == "(" and self._is_type(cursor.peek(1)):
            kind = self.reader.type_name(Cursor(cursor.group()))
            if cursor.peek() == "{":
                return self._postfix(cursor, self._literal(cursor, kind))
            return self.temporary(self._unary(cursor), kind)
        return self._postfix(cursor, self._primary(cursor))

    def _is_type(self, token: str) -> bool:
        return token not in self.scope.locals and self.reader.table.starts_type(token)

    def _literal(self, cursor: Cursor, kind: CType) -> Value:
        node = self.graph.typed(self.graph.node("literal", self.scope.name, str(cursor.at)), kind)
        self.initialize(cursor, kind, node)
        return self.place(node, kind)

    def _prefixed(self, token: str, value: Value) -> Value:
        if token == "*":
            return self.pointed(value)
        if token == "&":
            return self._address(value)
        if token in ("!", "&&"):
            return Value(NOTHING)
        if token == "+":
            return value
        number = None if value.number is None else (-value.number if token == "-" else ~value.number)
        return Value(value.type, (self.graph.carve(value.nodes, self.scope.at),) if value.nodes else (), number=number)

    def _address(self, value: Value) -> Value:
        if value.function:
            return value
        if value.type.is_record and not value.places:
            return Value(value.type.pointer(), value.nodes)
        return Value(value.type.pointer(), tuple(self.graph.address(n) for n in value.places))

    def _bump(self, value: Value, token: str) -> Value:
        self._assign(value, self.arithmetic(value, Value(NOTHING), token[0]))
        return Value(value.type, value.nodes, value.places)

    def _sizeof(self, cursor: Cursor) -> Value:
        if cursor.peek() == "(" and self._is_type(cursor.peek(1)):
            return Value(NOTHING, size_of=self.reader.type_name(Cursor(cursor.group())))
        return Value(NOTHING, size_of=self._unary(cursor).type)

    # Places.

    def place(self, node: int, kind: CType) -> Value:
        """The value of a named place. An array or a struct stands for its address."""
        if kind.is_array or kind.is_record:
            return Value(kind, (self.graph.address(node),), (node,))
        return Value(kind, (node,), (node,))

    def pointed(self, value: Value) -> Value:
        """What a pointer points at."""
        if value.type.base == FUNCTION and len(value.type.steps) <= 1:
            return value
        if not value.type.points:
            raise Unfollowed("a number is read through")
        kind = value.type.target()
        if kind.is_record:
            return Value(kind, value.nodes)
        places = tuple(self.graph.content(n) for n in value.nodes)
        if kind.is_array:
            return Value(kind, value.nodes, places)
        return Value(kind, places, places)

    def _member(self, value: Value, name: str) -> Value:
        found = self.world.types.member(value.type.base, name)
        if found is None:
            raise Unfollowed(f"{value.type.base} has no field {name}")
        owner, kind = found
        return self.place(self.graph.typed(self.graph.node("field", owner, name), kind), kind)

    def _primary(self, cursor: Cursor) -> Value:
        token = cursor.take()
        if token == "(":
            cursor.at -= 1
            inner = Cursor(cursor.group())
            value = self.block(inner) if inner.peek() == "{" else self.comma(inner)
            if inner.peek():
                raise Unfollowed(f"{inner.peek()} stands in an expression")
            return value
        number = _NUMBER.fullmatch(token)
        if number:
            digits = number.group(1)
            return Value(NOTHING, number=int(digits, 8 if digits.isdigit() and digits[0] == "0" else 0))
        if token[0] == '"':
            while cursor.peek()[:1] == '"':
                cursor.take()
            return Value(CType(BYTE, (POINTER,)))
        if token[0].isdigit() or token[0] == ".":
            return Value(CType(FLOAT))
        if token[0] == "'":
            return Value(NOTHING)
        if not token.isidentifier():
            raise Unfollowed(f"{token} opens no expression")
        return self._name(token, cursor)

    def block(self, cursor: Cursor) -> Value:
        """A statement expression. Only the reader of a function body can read one."""
        raise Unfollowed(f"a statement stands in an expression before {cursor.peek()}")

    def _name(self, name: str, cursor: Cursor) -> Value:
        known = self.scope.locals.get(name) or self.scope.variables.get(name)
        if known is not None:
            return self.place(*known)
        function = self.scope.functions.get(name) or self.world.functions.get(name)
        if function is not None:
            if cursor.peek() != "(":
                self.world.taken.add(function.key)
            return Value(function.type, (self.graph.node("function", function.key),), function=function.key)
        if name in self.world.variables:
            kind = self.world.variables[name]
            return self.place(self.graph.typed(self.graph.node("global", name), kind), kind)
        if cursor.peek() == "(":
            return Value(CType(FUNCTION, (), CType(INT)), function=name)
        return Value(NOTHING)

    def _postfix(self, cursor: Cursor, value: Value) -> Value:
        while token := cursor.peek():
            if token == "[":
                value = self._index(value, self.comma(Cursor(cursor.group())))
            elif token in (".", "->"):
                cursor.take()
                value = self._member(value, cursor.take())
            elif token == "(":
                value = self._call(value, self._arguments(Cursor(cursor.group())))
            elif token in ("++", "--"):
                value = self._bump(value, cursor.take())
            else:
                break
        return value

    def _index(self, value: Value, index: Value) -> Value:
        if index.type.points:
            value, index = index, value
        if not value.type.points:
            raise Unfollowed("a number is indexed")
        self.graph.step(value.nodes, index.number, True, self.scope.at)
        return self.pointed(Value(value.type.decayed(), value.nodes))

    # Calls.

    def _arguments(self, cursor: Cursor) -> list[Value]:
        out: list[Value] = []
        while cursor.peek():
            if self._is_type(cursor.peek()):
                self.reader.type_name(Cursor(cursor.until(frozenset({","}))))
                out.append(Value(NOTHING))
            else:
                out.append(self.assignment(cursor))
            if cursor.peek():
                cursor.expect(",")
        return out

    def _call(self, callee: Value, arguments: list[Value]) -> Value:
        kind = callee.type
        result = (kind.result if kind.base == FUNCTION else None) or CType(UNKNOWN)
        if not callee.function:
            node = self.graph.typed(self.graph.node("result", self.scope.name, self._count()), result)
            self.world.indirect.append(IndirectCall(callee.nodes, arguments, node, self.scope.at))
            return self._given(node, result)
        name = callee.function
        plain = name.rsplit(":", 1)[-1]
        if plain in _COPIES | _FILLS and self._moves_block(plain, arguments):
            return Value(result, arguments[0].nodes)
        self.world.direct.add(name)
        self.pass_arguments(name, arguments)
        return self._given(self.graph.typed(self.graph.node("return", name), result), result)

    def _count(self) -> str:
        self._casts += 1
        return str(self._casts)

    def _given(self, node: int, result: CType) -> Value:
        if result.is_record:
            return Value(result, (self.graph.address(node),))
        return Value(result, (node,))

    def pass_arguments(self, name: str, arguments: list[Value]) -> None:
        """Copy each argument to the parameter of a function in its place."""
        signature = self.world.signature(name)
        params = signature.type.params if signature else ()
        for place, value in enumerate(arguments):
            node = self.graph.node("parameter", name, str(place))
            if place < len(params):
                self.graph.typed(node, params[place])
            self.store(value, node, params[place] if place < len(params) else NOTHING)

    def _moves_block(self, name: str, arguments: list[Value]) -> bool:
        """Read a copy or fill of whole objects as one. Any other size stays a call."""
        fills = name in _FILLS
        first = arguments[0].type.decayed() if arguments else NOTHING
        if not first.points or not first.target().is_record or arguments[-1].size_of != first.target():
            return False
        if fills:
            return True
        if len(arguments) != BLOCK_COPY or arguments[1].type.decayed() != first:
            return False
        for one in arguments[0].nodes:
            for other in arguments[1].nodes:
                self.graph.same(one, other)
        return True

    # Values in braces.

    def initialize(self, cursor: Cursor, kind: CType, node: int) -> None:
        """Copy the value after a `=` to a place."""
        if cursor.peek() != "{":
            self.store(self.assignment(cursor), node, kind)
            return
        inner = Cursor(cursor.group())
        self._fill(inner, kind, node, whole=True)
        if inner.peek():
            raise Unfollowed(f"{inner.peek()} stands after the last value")

    def _element(self, cursor: Cursor, kind: CType, node: int) -> None:
        """One value of a list. A struct or array without its own braces takes its values from the list around it."""
        if cursor.peek() == "{" or not (kind.is_array or kind.is_record):
            self.initialize(cursor, kind, node)
            return
        start = cursor.at
        if cursor.peek() not in (".", "["):
            value = self.assignment(cursor)
            if value.type.is_record or cursor.tokens[start][:1] == '"':
                return
            cursor.at = start
        self._fill(cursor, kind, node, whole=False)

    def _fill(self, cursor: Cursor, kind: CType, node: int, whole: bool) -> None:
        if kind.is_array:
            self._fill_array(cursor, kind, node, whole)
        elif kind.is_record:
            self._fill_record(cursor, kind, whole)
        elif cursor.peek():
            self._element(cursor, kind, node)
            cursor.accept(",")

    def _fill_array(self, cursor: Cursor, kind: CType, node: int, whole: bool) -> None:
        count = kind.steps[0] if isinstance(kind.steps[0], int) else -1
        done = 0
        while cursor.peek() and (whole or count < 0 or done < count):
            if cursor.peek() == "[":
                cursor.group()
                cursor.expect("=")
            self._element(cursor, kind.target(), node)
            done += 1
            if not cursor.accept(","):
                break
            if not whole and done == count:
                cursor.at -= 1

    def _fill_record(self, cursor: Cursor, kind: CType, whole: bool) -> None:
        record = self.world.types.records.get(kind.base)
        if record is None:
            raise Unfollowed(f"the fields of {kind.base} are not known")
        names = list(record.fields)
        done = 0
        while cursor.peek() and done < len(names):
            if cursor.accept("."):
                done = names.index(cursor.take())
                cursor.expect("=")
            elif cursor.peek(1) == ":":
                done = names.index(cursor.take())
                cursor.take()
            owner, field_kind = record.fields[names[done]]
            field_node = self.graph.typed(self.graph.node("field", owner, names[done]), field_kind)
            self._element(cursor, field_kind, field_node)
            done = len(names) if record.union else done + 1
            if not cursor.accept(","):
                break
            if not whole and done == len(names):
                cursor.at -= 1

    def assembly(self, cursor: Cursor) -> None:
        """Every operand of an `asm` statement is used by code that is not C."""
        inner = Cursor(cursor.group())
        while inner.peek():
            if inner.peek() == "(":
                value = self.comma(Cursor(inner.group()))
                for node in {*value.nodes, *value.places}:
                    self.graph.outside.setdefault(node, "assembly")
            else:
                inner.take()


def is_assembly(token: str) -> bool:
    """True for a word that opens an `asm` statement."""
    return token in _ASM


def _is_raw(kind: CType) -> bool:
    """True for a pointer whose steps are bytes."""
    return kind.steps == (POINTER,) and kind.base in (VOID, BYTE, UNKNOWN)


def _fold(left: int | None, right: int | None, operator: str) -> int | None:
    if left is None or right is None:
        return None
    small = 32
    results = {"+": left + right, "-": left - right, "*": left * right, "|": left | right, "&": left & right}
    if operator in ("<<", ">>") and 0 <= right < small:
        return left << right if operator == "<<" else left >> right
    return results.get(operator)
