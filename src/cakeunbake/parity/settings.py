"""A table of a case file, read with its types. A missing key, another type or a key nobody reads is refused."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TypeVar

from cakeunbake.parity.contract import ParityError

T = TypeVar("T")


class Settings:
    """One table. `where` is its place in the file, for the message of a refusal."""

    def __init__(self, table: Mapping[str, object], where: str) -> None:
        self._table, self.where = table, where
        self._read: set[str] = set()
        self._inner: dict[str, tuple[Settings, ...]] = {}

    def _get(self, key: str, good: Callable[[object], bool], kind: str) -> object:
        self._read.add(key)
        if key not in self._table:
            raise ParityError(f"{self.where} needs {key}, {kind}")
        value = self._table[key]
        if not good(value):
            raise ParityError(f"{self.where}: {key} is not {kind}")
        return value

    def text(self, key: str) -> str:
        """A text that is not empty."""
        return str(self._get(key, lambda v: isinstance(v, str) and bool(v), "a text"))

    def whole(self, key: str) -> int:
        """A whole number."""
        value = self._get(key, lambda v: isinstance(v, int) and not isinstance(v, bool), "a whole number")
        return int(str(value))

    def number(self, key: str) -> float:
        """Any number."""
        return float(str(self._get(key, _is_number, "a number")))

    def _list(self, key: str, good: Callable[[object], bool], make: Callable[[str], T], kind: str) -> tuple[T, ...]:
        value = self._get(key, lambda v: isinstance(v, list) and bool(v) and all(map(good, v)), f"a list of {kind}")
        return tuple(make(str(one)) for one in value) if isinstance(value, list) else ()

    def texts(self, key: str) -> tuple[str, ...]:
        """A list of texts."""
        return self._list(key, lambda v: isinstance(v, str), str, "texts")

    def wholes(self, key: str) -> tuple[int, ...]:
        """A list of whole numbers."""
        return self._list(key, lambda v: isinstance(v, int) and not isinstance(v, bool), int, "whole numbers")

    def numbers(self, key: str) -> tuple[float, ...]:
        """A list of numbers."""
        return self._list(key, _is_number, float, "numbers")

    def _open(self, key: str, rows: Mapping[str, object]) -> tuple[Settings, ...]:
        """The same objects on every call, so that what one reader read counts for all."""
        if key not in self._inner:
            self._inner[key] = tuple(Settings(row, where) for where, row in rows.items() if isinstance(row, dict))
        return self._inner[key]

    def table(self, key: str) -> Settings:
        """A table inside this one."""
        value = self._get(key, lambda v: isinstance(v, dict), "a table")
        return self._open(key, {f"{self.where}.{key}": value})[0]

    def tables(self, key: str) -> tuple[Settings, ...]:
        """A list of tables."""
        value = self._get(key, _is_tables, "a list of tables")
        rows = value if isinstance(value, list) else []
        return self._open(key, {f"{self.where}.{key}[{number}]": row for number, row in enumerate(rows)})

    def has(self, key: str) -> bool:
        """Whether a key that MAY be left out is there."""
        return key in self._table

    def named_texts(self) -> dict[str, str]:
        """The whole table, where every key is a name and every value a text."""
        return {key: self.text(key) for key in self._table}

    def named_wholes(self) -> dict[str, int]:
        """The whole table, where every key is a name and every value a whole number."""
        return {key: self.whole(key) for key in self._table}

    def close(self) -> None:
        """Refuse a key that nobody read: a name with a slip in it must not pass."""
        unread = sorted(set(self._table) - self._read)
        if unread:
            raise ParityError(f"{self.where} holds {', '.join(unread)}, which nothing reads")
        for tables in self._inner.values():
            for inner in tables:
                inner.close()


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_tables(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(row, dict) for row in value)
