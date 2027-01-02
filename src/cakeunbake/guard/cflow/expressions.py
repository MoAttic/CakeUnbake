"""Reads C expressions and writes down every copy, cast and step of a pointer in them."""

from __future__ import annotations

import re

from cakeunbake.guard.cflow.graph import OBJECT, PARAMETER, RETURN, Made
from cakeunbake.guard.cflow.places import Places
from cakeunbake.guard.cflow.sources import WAY
from cakeunbake.guard.cflow.tokens import Cursor, Unfollowed
from cakeunbake.guard.cflow.types import BYTE, FLOAT, FUNCTION, INT, NOTHING, POINTER, UNKNOWN, VOID, CType
from cakeunbake.guard.cflow.world import IndirectCall, Value

LEVELS = (
    ("||",), ("&&",), ("|",), ("^",), ("&",), ("==", "!="), ("<", ">", "<=", ">="), ("<<", ">>"), ("+", "-"),
    ("*", "/", "%"),
)  # fmt: skip
_LEVEL = {operator: level for level, operators in enumerate(LEVELS) for operator in operators}
NO_VALUE = frozenset({"||", "&&", "==", "!=", "<", ">", "<=", ">="})
_ASSIGN = frozenset({"=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>="})
_NUMBER = re.compile(r"(0[xX][0-9a-fA-F]+|\d+)[uUlL]*")
COPIES = frozenset({"memcpy", "__builtin_memcpy", "memmove", "__builtin_memmove", "bcopy", "_bcopy"})
FILLS = frozenset({"memset", "__builtin_memset", "bzero", "_bzero", "__builtin_bzero"})
_ASM = frozenset({"asm", "__asm__", "__asm"})
_BLOCK_COPY = 3
_OCTAL = 8


class Expressions(Places):
    """Reads the expressions of one scope."""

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
        self.assign(left, right)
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
        if level == len(LEVELS):
            return self._unary(cursor)
        value = self._binary(cursor, level + 1)
        while _LEVEL.get(cursor.peek()) == level:
            operator = cursor.take()
            right = self._binary(cursor, level + 1)
            if operator in NO_VALUE:
                self.compare(value, right)
                value = Value(NOTHING)
            else:
                value = self.arithmetic(value, right, operator)
        return value

    def _unary(self, cursor: Cursor) -> Value:
        word = cursor.peek()
        if word in ("++", "--"):
            cursor.take()
            return self.bump(self._unary(cursor), word)
        if word in ("+", "-", "~", "!", "&", "*", "&&"):
            cursor.take()
            return self._prefixed(word, self._unary(cursor))
        if word in ("sizeof", "__alignof__", "_Alignof"):
            cursor.take()
            return self._sizeof(cursor)
        if word == "(" and self._is_type(cursor.peek(1)):
            return self._cast(cursor)
        cursor.accept("__extension__")
        return self._postfix(cursor, self._primary(cursor))

    def _cast(self, cursor: Cursor) -> Value:
        kind = self.reader.type_name(Cursor(cursor.group()))
        if cursor.peek() == "{":
            return self._postfix(cursor, self._literal(cursor, kind))
        return self.temporary(self._unary(cursor), kind)

    def _is_type(self, word: str) -> bool:
        return word not in self.scope.locals and self.reader.table.starts_type(word)

    def _literal(self, cursor: Cursor, kind: CType) -> Value:
        node = self.graph.typed(self.graph.node("literal", self.scope.name, str(cursor.at)), kind)
        self.initialize(cursor, kind, node)
        return self.place(node, kind)

    def _prefixed(self, word: str, value: Value) -> Value:
        if word == "*":
            return self.pointed(value)
        if word == "&":
            return self.address(value)
        if word in ("!", "&&"):
            return Value(NOTHING)
        if word == "+":
            return value
        number = value.number
        if number is not None:
            number = -number if word == "-" else ~number
        nodes = (self.graph.carve(value.nodes, self.scope.at),) if value.nodes else ()
        return Value(value.type, nodes, number=number)

    def _sizeof(self, cursor: Cursor) -> Value:
        if cursor.peek() == "(" and self._is_type(cursor.peek(1)):
            return Value(NOTHING, size_of=self.reader.type_name(Cursor(cursor.group())))
        return Value(NOTHING, size_of=self._unary(cursor).type)

    def _primary(self, cursor: Cursor) -> Value:
        word = cursor.peek()
        if word == "(":
            return self._bracket(Cursor(cursor.group()))
        cursor.take()
        if word.isidentifier():
            return self._name(word, cursor)
        if word[:1] == '"':
            while cursor.peek()[:1] == '"':
                cursor.take()
            return Value(CType(BYTE, (POINTER,)))
        return constant(word)

    def _bracket(self, inner: Cursor) -> Value:
        value = self.block(inner) if inner.peek() == "{" else self.comma(inner)
        if inner.peek():
            raise Unfollowed(f"{inner.peek()} stands in an expression")
        return value

    def initialize(self, cursor: Cursor, kind: CType, node: int) -> None:
        """Copy the value after a `=` to a place. Only the reader of lists of values can read one."""
        raise Unfollowed(f"{kind.base} takes a value before {cursor.peek()} at {self.graph.keys[node]}")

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
        if WAY in name:
            raise Unfollowed(f"{name} is a type and stands for a value")
        if cursor.peek() == "(":
            return Value(CType(FUNCTION, (), CType(INT)), function=name)
        return Value(NOTHING)

    def _postfix(self, cursor: Cursor, value: Value) -> Value:
        while word := cursor.peek():
            if word == "[":
                value = self._index(value, self.comma(Cursor(cursor.group())))
            elif word in (".", "->"):
                cursor.take()
                value = self.member(value, cursor.take())
            elif word == "(":
                value = self._call(value, self._arguments(Cursor(cursor.group())))
            elif word in ("++", "--"):
                value = self.bump(value, cursor.take())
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
            node = self.graph.typed(self.graph.node("result", self.scope.name, self.count()), result)
            self.world.indirect.append(IndirectCall(callee.nodes, arguments, node, self.scope.at))
            return self._given(node, result)
        name = callee.function
        plain = name.rsplit(":", 1)[-1]
        if plain in COPIES | FILLS and self._moves_block(plain, arguments):
            return Value(result, arguments[0].nodes)
        self.world.direct.add(name)
        self.pass_arguments(name, arguments)
        if name in self.world.bodies and arguments and result == CType(VOID, (POINTER,)):
            return self._made(name, arguments, result)
        return self._given(self.graph.typed(self.graph.node(RETURN, name), result), result)

    def _made(self, name: str, arguments: list[Value], result: CType) -> Value:
        """What a function that may be an allocator gives. Only the whole tree can say whether it is a new object."""
        made = self.graph.typed(self.graph.node(OBJECT, self.scope.name, self.count()), result)
        units = tuple(one.size_of or one.holds for one in arguments)
        self.graph.made[made] = Made(name, units, tuple(one.number for one in arguments), self.scope.at)
        self.graph.where[made] = self.scope.at
        return Value(result, (made,))

    def _given(self, node: int, result: CType) -> Value:
        if result.is_record:
            return Value(result, (self.graph.address(node),))
        return Value(result, (node,))

    def pass_arguments(self, name: str, arguments: list[Value]) -> None:
        """Copy each argument to the parameter of a function in its place."""
        signature = self.world.signature(name)
        params = signature.type.params if signature else ()
        for place, value in enumerate(arguments):
            node = self.graph.node(PARAMETER, name, str(place))
            if place < len(params):
                self.graph.typed(node, params[place])
            self.store(value, node, params[place] if place < len(params) else NOTHING)

    def _moves_block(self, name: str, arguments: list[Value]) -> bool:
        """Read a copy or fill of whole objects as one. Any other size stays a call."""
        fills = name in FILLS
        first = arguments[0].type.decayed() if arguments else NOTHING
        whole = first.points and first.target().is_record
        if not whole or arguments[-1].size_of != first.target():
            return False
        if fills:
            return True
        if len(arguments) != _BLOCK_COPY or arguments[1].type.decayed() != first:
            return False
        for one in arguments[0].nodes:
            for other in arguments[1].nodes:
                self.graph.same(one, other)
        return True

    def assembly(self, cursor: Cursor) -> None:
        """Every operand of an `asm` statement is used by code that is not C."""
        inner = Cursor(cursor.group())
        while inner.peek():
            if inner.peek() == "(":
                value = self.comma(Cursor(inner.group()))
                for node in {*value.nodes, *value.places}:
                    self.graph.leaves(node, "assembly")
            else:
                inner.take()


def is_assembly(word: str) -> bool:
    """True for a word that opens an `asm` statement."""
    return word in _ASM


def constant(word: str) -> Value:
    """A number or a character."""
    number = _NUMBER.fullmatch(word)
    if number:
        digits = number.group(1)
        octal = digits.isdigit() and digits[:1] == "0"
        return Value(NOTHING, number=int(digits, _OCTAL if octal else 0))
    if word[:1] == "'":
        return Value(NOTHING)
    if word[:1].isdigit() or word[:1] == ".":
        return Value(CType(FLOAT))
    raise Unfollowed(f"{word or 'the end'} opens no expression")
