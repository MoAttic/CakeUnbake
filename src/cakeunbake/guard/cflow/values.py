"""Reads the values that a declaration gives in braces, each to the field or element it lands in."""

from __future__ import annotations

from typing import override

from cakeunbake.guard.cflow.expressions import Expressions
from cakeunbake.guard.cflow.graph import FIELD
from cakeunbake.guard.cflow.tokens import Cursor, Unfollowed
from cakeunbake.guard.cflow.types import CType


class Values(Expressions):
    """Reads expressions and lists of values."""

    @override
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
        last = -1 if whole else count
        while cursor.peek() and done != last:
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
            field_node = self.graph.typed(self.graph.node(FIELD, owner, names[done]), field_kind)
            self._element(cursor, field_kind, field_node)
            done = len(names) if record.union else done + 1
            if not cursor.accept(","):
                break
            if not whole and done == len(names):
                cursor.at -= 1
