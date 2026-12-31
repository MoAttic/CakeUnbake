"""Reads the statements of a function body, and the declarations of a file, down to their expressions."""

from __future__ import annotations

from typing import override

from cakeunbake.guard.cflow.expressions import Expressions, Signature, Value, is_assembly
from cakeunbake.guard.cflow.tokens import Cursor, Unfollowed
from cakeunbake.guard.cflow.types import FUNCTION, NOTHING, CType, Declared

_END = frozenset({";"})
_CONDITIONS = frozenset({"if", "while", "switch"})
_JUMPS = frozenset({"break", "continue", "goto"})


class Statements(Expressions):
    """Reads one function body."""

    def body(self, tokens: list[str], returns: int, kind: CType) -> None:
        """Read every statement. `returns` is the place of what the function gives back."""
        self._returns = (returns, kind)
        cursor = Cursor(tokens)
        while cursor.peek():
            self._statement(cursor)

    @override
    def block(self, cursor: Cursor) -> Value:
        inner = Cursor(cursor.group())
        value = Value(NOTHING)
        while inner.peek():
            value = self._statement(inner)
        return value

    def _statement(self, cursor: Cursor) -> Value:
        token = cursor.peek()
        if token == "{":
            around = dict(self.scope.locals)
            self.block(cursor)
            self.scope.locals = around
        elif token in _CONDITIONS:
            cursor.take()
            self.comma(Cursor(cursor.group()))
        elif token == "for":
            cursor.take()
            self._for(Cursor(cursor.group()))
        elif token in ("else", "do", ";"):
            cursor.take()
        elif token in _JUMPS:
            cursor.until(_END)
            cursor.expect(";")
        elif token in ("case", "default"):
            cursor.until(frozenset({":"}))
            cursor.expect(":")
        elif is_assembly(token):
            self._assembly(cursor)
        else:
            return self._plain(cursor)
        return Value(NOTHING)

    def _assembly(self, cursor: Cursor) -> None:
        while cursor.peek() not in ("(", ""):
            cursor.take()
        self.assembly(cursor)
        cursor.expect(";")

    def _plain(self, cursor: Cursor) -> Value:
        """A `return`, a label, a declaration or an expression."""
        if cursor.accept("return"):
            if cursor.peek() != ";":
                self.store(self.comma(cursor), *self._returns)
            cursor.expect(";")
            return Value(NOTHING)
        if cursor.peek(1) == ":" and cursor.peek().isidentifier():
            cursor.take()
            cursor.take()
            return Value(NOTHING)
        if self._declares(cursor):
            self._declaration(cursor)
            cursor.expect(";")
            return Value(NOTHING)
        value = self.comma(cursor)
        cursor.expect(";")
        return value

    def _declares(self, cursor: Cursor) -> bool:
        token = cursor.peek()
        return token == "typedef" or (token not in self.scope.locals and self.reader.table.starts_type(token))

    def _for(self, cursor: Cursor) -> None:
        if cursor.peek() != ";":
            if self._declares(cursor):
                self._declaration(cursor)
            else:
                self.comma(cursor)
        cursor.expect(";")
        if cursor.peek() != ";":
            self.comma(cursor)
        cursor.expect(";")
        if cursor.peek():
            self.comma(cursor)
        if cursor.peek():
            raise Unfollowed(f"{cursor.peek()} stands in a for")

    def _declaration(self, cursor: Cursor) -> None:
        alias = cursor.accept("typedef")
        shared = cursor.peek() == "extern"
        base = self.reader.specifier(cursor)
        while cursor.peek() not in (";", ""):
            one = self.reader.declarator(cursor, base)
            if alias:
                self.world.types.define(one.name, one.type)
            elif one.type == CType(FUNCTION, (), one.type.result, one.type.params):
                self.world.functions.setdefault(one.name, Signature(one.name, one.type))
            elif not shared:
                self._local(cursor, one)
            elif one.name in self.scope.locals:
                raise Unfollowed(f"{one.name} is declared again as a global")
            else:
                self.world.variables.setdefault(one.name, one.type)
            if not cursor.accept(","):
                break

    def _local(self, cursor: Cursor, one: Declared) -> None:
        node = self.graph.node("local", self.scope.name, one.name)
        turn = 0
        while self.graph.types[node] not in (None, one.type):
            turn += 1
            node = self.graph.node("local", self.scope.name, one.name, str(turn))
        self.scope.locals[one.name] = (self.graph.typed(node, one.type), one.type)
        if cursor.accept("="):
            self.initialize(cursor, one.type, node)
