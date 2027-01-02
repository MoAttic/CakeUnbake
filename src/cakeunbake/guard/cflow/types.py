"""The C types of a tree, as far as a pointer needs them: what it points at and through how many steps."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from cakeunbake.guard.cflow.tokens import Cursor, Unfollowed

POINTER = "*"
UNNAMED = "unnamed."
"""What the name made for a struct with neither a tag nor an alias starts with."""
UNKNOWN = "?"
VOID, BYTE, INT, FLOAT, FUNCTION = "void", "byte", "int", "float", "function"
SCALARS = frozenset({BYTE, INT, FLOAT, UNKNOWN})
_BUILTIN = {
    **dict.fromkeys(("char", "u8", "s8", "vu8", "vs8", "uint8_t", "int8_t", "byte", "uchar", "u_char"), BYTE),
    **dict.fromkeys(("short", "int", "long", "signed", "unsigned", "_Bool", "ushort", "uint", "ulong"), INT),
    **dict.fromkeys(("u_short", "u_int", "u_long", "size_t", "ptrdiff_t", "wchar_t", "uintptr_t", "intptr_t"), INT),
    **{f"{sign}{bits}": INT for sign in ("u", "s", "vu", "vs") for bits in (16, 32, 64)},
    **{f"{sign}{bits}_t": INT for sign in ("int", "uint") for bits in (16, 32, 64)},
    **dict.fromkeys(("float", "double", "f32", "f64"), FLOAT),
    "void": VOID,
    "__builtin_va_list": VOID,
    "va_list": VOID,
}
_QUALIFIERS = frozenset(
    {
        *("const", "volatile", "static", "extern", "register", "inline", "auto", "restrict", "__restrict"),
        *("__inline", "__inline__", "__const", "__volatile__", "__volatile", "__extension__", "__signed__"),
    }
)
_ATTRIBUTES = frozenset({"__attribute__", "__attribute", "__declspec", "_Alignas", "__asm__", "asm", "__asm"})
_TYPEOF = frozenset({"typeof", "__typeof__", "__typeof"})
_BODIES = frozenset({"struct", "union", "enum"})
_OPENS = _QUALIFIERS | _BODIES | _TYPEOF
_JOINED = frozenset(re.findall(r"\w+", "char short int long signed unsigned float double"))
"""The words of C that make one type together, such as `unsigned long`."""
_SIZE = re.compile(r"0[xX][0-9a-fA-F]+|[1-9]\d*|0")


@dataclass(frozen=True, slots=True)
class CType:
    """A type: the name at its core, and the pointer and array steps to it from the outside in.

    `T *a[4]` has the steps `(4, "*")`. An array of unknown length has the step -1. `result` is what a function at
    the core gives back, and `params` what it takes.
    """

    base: str
    steps: tuple[int | str, ...] = ()
    result: CType | None = None
    params: tuple[CType, ...] = ()

    @property
    def points(self) -> bool:
        """True for a pointer and for an array, which turns into one."""
        return bool(self.steps)

    def target(self) -> CType:
        """What a pointer or array of this type holds."""
        if not self.steps:
            return CType(UNKNOWN)
        return replace(self, steps=self.steps[1:])

    def pointer(self) -> CType:
        """A pointer to this type."""
        return replace(self, steps=(POINTER, *self.steps))

    def decayed(self) -> CType:
        """The type as a value: an array turns into a pointer to its first element."""
        return self.target().pointer() if self.is_array else self

    @property
    def is_array(self) -> bool:
        """True when the outermost step is an array."""
        return bool(self.steps) and self.steps[0] != POINTER

    @property
    def is_record(self) -> bool:
        """True for a struct or union held by value."""
        return not self.steps and self.base not in (VOID, FUNCTION, *SCALARS)

    @property
    def is_carrier(self) -> bool:
        """True when a value of this type can hold a pointer and does not say to what: `void *` or an integer."""
        if not self.steps:
            return self.base in (INT, VOID, UNKNOWN)
        return len(self.steps) == 1 and self.base == VOID


NOTHING = CType(INT)


@dataclass
class Declared:
    """One declared name with its type, and for a function the names of its parameters."""

    name: str
    type: CType
    params: tuple[str, ...] = ()


@dataclass
class Record:
    """One struct or union: the type of each field and the record that declares it, nested unnamed ones included."""

    union: bool
    fields: dict[str, tuple[str, CType]] = field(default_factory=dict)


@dataclass
class TypeTable:
    """Every type name of a tree."""

    typedefs: dict[str, list[CType]] = field(default_factory=dict)
    records: dict[str, Record] = field(default_factory=dict)
    tags: set[str] = field(default_factory=set)
    typeof: Callable[[list[str]], CType] | None = None
    unsure: dict[str, str] = field(default_factory=dict)
    """Each struct with a field that two editions declare with types of two kinds, and that field."""
    _met: dict[tuple[str, str], CType] = field(default_factory=dict)
    _nested: dict[tuple[str, ...], str] = field(default_factory=dict)
    _known: dict[str, CType | None] = field(default_factory=dict)

    def define(self, name: str, kind: CType) -> None:
        """Keep one meaning of a typedef name."""
        if kind.base != name or kind.steps:
            known = self.typedefs.setdefault(name, [])
            if kind not in known:
                known.append(kind)
                self._known.clear()

    def is_type(self, name: str) -> bool:
        """True for a name that can start a declaration."""
        return name in _BUILTIN or name in self.typedefs or name in self.tags

    def starts_type(self, token: str) -> bool:
        """True for a token that opens a type."""
        return token in _OPENS or self.is_type(token)

    def named(self, name: str) -> CType:
        """The type a name stands for, with every typedef followed. Meanings that disagree give an unknown type."""
        if name in _BUILTIN:
            return CType(_BUILTIN[name])
        if name not in self._known:
            self._known[name] = None
            meanings = {self.settle(kind) for kind in self.typedefs.get(name, [])}
            if not meanings:
                self._known[name] = CType(name)
            else:
                self._known[name] = meanings.pop() if len(meanings) == 1 else CType(UNKNOWN)
        return self._known[name] or CType(name)

    def settle(self, kind: CType) -> CType:
        """A type with the name at its core followed to the end."""
        if kind.base in (FUNCTION, UNKNOWN) or kind.base in self.records:
            return kind
        core = self.named(kind.base)
        return replace(core, steps=(*kind.steps, *core.steps))

    def forget(self) -> None:
        """Drop what the first passes met, when not every type name was known."""
        self._met.clear()
        self.unsure.clear()

    def meet(self, record: str, name: str, kind: CType) -> None:
        """Compare the type of a field with the one another edition gives it. Only the lengths of arrays may differ."""
        flat = replace(kind, steps=tuple(-1 if isinstance(step, int) else step for step in kind.steps))
        if self._met.setdefault((record, name), flat) != flat:
            self.unsure.setdefault(record, name)

    def inner(self, record: str, declaration: list[str]) -> str:
        """The name of a struct written inside another. One that two editions declare alike has one name."""
        return self._nested.setdefault((record, *declaration), f"{record}.{len(self._nested) + 1}")

    def member(self, record: str, name: str) -> tuple[str, CType] | None:
        """The record that declares a field and the type of the field."""
        found = self.records.get(record)
        return found.fields.get(name) if found else None


class TypeReader:
    """Reads type names and declarators from tokens, and keeps the struct bodies it meets."""

    def __init__(self, table: TypeTable) -> None:
        self.table = table

    def specifier(self, cursor: Cursor, owner: str = "") -> CType:
        """The type before the first declarator. A body met here is kept under its tag, or a name made from `owner`."""
        self._skip_all(cursor)
        found = self._builtin(cursor) or self._named(cursor, owner)
        if found is None:
            raise Unfollowed(f"no type stands before {cursor.peek() or 'the end'}")
        self._skip_all(cursor)
        return found

    def _builtin(self, cursor: Cursor) -> CType | None:
        """A type written as one or more words of C, such as `unsigned long`."""
        kinds: list[str] = []
        joins = True
        while joins and (kind := _BUILTIN.get(cursor.peek())):
            joins = cursor.peek() in _JOINED
            if kinds and not joins:
                break
            kinds.append(kind)
            cursor.take()
            self._skip_all(cursor)
        return CType(next((k for k in kinds if k != INT), INT)) if kinds else None

    def _skip_all(self, cursor: Cursor) -> None:
        while self._skips(cursor):
            pass

    def _skips(self, cursor: Cursor) -> bool:
        """Move past one qualifier or attribute."""
        word = cursor.peek()
        if word in _ATTRIBUTES:
            self._skip_attribute(cursor)
        elif word in _QUALIFIERS:
            cursor.take()
        else:
            return False
        return True

    def _named(self, cursor: Cursor, owner: str) -> CType | None:
        """A type that is no plain number: a struct, an expression's or one with a name of its own."""
        word = cursor.peek()
        if word in _BODIES:
            return self._body(cursor, owner)
        if word in _TYPEOF:
            cursor.take()
            return self._typeof(cursor.group())
        return self.table.named(cursor.take()) if self.table.is_type(word) else None

    @staticmethod
    def _skip_attribute(cursor: Cursor) -> None:
        cursor.take()
        while cursor.peek() in _QUALIFIERS:
            cursor.take()
        if cursor.peek() == "(":
            cursor.group()

    def _typeof(self, tokens: list[str]) -> CType:
        inner = Cursor(tokens)
        if self.table.starts_type(inner.peek()):
            return self.type_name(inner)
        if self.table.typeof is None:
            raise Unfollowed("typeof an expression outside a function")
        return self.table.typeof(tokens)

    def _body(self, cursor: Cursor, owner: str) -> CType:
        kind = cursor.take()
        while cursor.peek() in _ATTRIBUTES:
            self._skip_attribute(cursor)
        tag = cursor.take() if cursor.peek().isidentifier() else ""
        if kind == "enum":
            if cursor.peek() == "{":
                cursor.group()
            return CType(INT)
        if cursor.peek() != "{":
            self.table.tags.add(tag)
            return self.table.named(tag)
        name = tag or owner or f"{UNNAMED}{len(self.table.records)}"
        self.table.tags.add(name)
        self.record(name, kind == "union", cursor.group())
        return CType(name)

    def record(self, name: str, union: bool, tokens: list[str]) -> None:
        """Keep the fields of one struct or union body."""
        record = self.table.records.setdefault(name, Record(union))
        self.table.meet(name, "", CType(str(union)))
        cursor = Cursor(tokens)
        while cursor.peek():
            if cursor.accept(";"):
                continue
            start = cursor.at
            owner = self.table.inner(name, cursor.until(frozenset({";"})))
            cursor.at = start
            base = self.specifier(cursor, owner)
            if cursor.accept(";"):
                inner = self.table.records.get(base.base)
                if inner is not None and not base.steps:
                    record.fields.update(inner.fields)
                continue
            for one in self.declarators(cursor, base):
                self.table.meet(name, one.name, one.type)
                record.fields[one.name] = (name, one.type)
            cursor.expect(";")

    def declarators(self, cursor: Cursor, base: CType) -> list[Declared]:
        """The names of one declaration that gives no values."""
        out = [self.declarator(cursor, base)]
        while cursor.accept(","):
            out.append(self.declarator(cursor, base))
        return out

    def declarator(self, cursor: Cursor, base: CType) -> Declared:
        """One declared name, or none for an abstract type, with the type its stars and brackets give it."""
        while self._skips(cursor) or cursor.peek() == POINTER:
            if cursor.accept(POINTER):
                base = base.pointer()
        inner: list[str] | None = None
        name = ""
        if cursor.peek() == "(" and self._is_inner(cursor.peek(1)):
            inner = cursor.group()
        elif cursor.peek().isidentifier():
            name = cursor.take()
        kind, params = self._suffix(cursor, base)
        if cursor.accept(":"):
            cursor.until(frozenset({",", ";", "="}))
        while cursor.peek() in _ATTRIBUTES:
            self._skip_attribute(cursor)
        if inner is None:
            return Declared(name, kind, params)
        found = self.declarator(Cursor(inner), kind)
        return Declared(found.name, found.type, found.params or params)

    def _is_inner(self, word: str) -> bool:
        """True for what follows the bracket around a declarator, and not the one around parameters."""
        if word in (POINTER, "("):
            return True
        return word.isidentifier() and not self.table.starts_type(word)

    def _suffix(self, cursor: Cursor, base: CType) -> tuple[CType, tuple[str, ...]]:
        """What the brackets and parentheses after a name make of its type."""
        sizes: list[int | str] = []
        while cursor.peek() == "[":
            size = _SIZE.fullmatch("".join(cursor.group()))
            sizes.append(int(size.group(0), 0) if size else -1)
        if sizes:
            return replace(base, steps=(*sizes, *base.steps)), ()
        if cursor.peek() != "(":
            return base, ()
        declared = self.parameters(Cursor(cursor.group()))
        names = tuple(one.name for one in declared)
        return CType(FUNCTION, (), base, tuple(one.type.decayed() for one in declared)), names

    def parameters(self, cursor: Cursor) -> list[Declared]:
        """The parameters of a function. `void` alone is none, and an old style name list has integers."""
        out: list[Declared] = []
        while cursor.peek():
            if cursor.accept("..."):
                break
            if self.table.starts_type(cursor.peek()):
                one = self.declarator(cursor, self.specifier(cursor))
                if one.type.base == FUNCTION and not one.type.steps:
                    one.type = one.type.pointer()
                out.append(one)
            else:
                raise Unfollowed(f"the parameter {cursor.peek()} has no known type")
            if cursor.peek():
                cursor.expect(",")
        return [] if [one.type for one in out] == [CType(VOID)] else out

    def type_name(self, cursor: Cursor) -> CType:
        """The type written in a cast or a `sizeof`."""
        base = self.specifier(cursor)
        kind = self.declarator(cursor, base).type
        if cursor.peek():
            raise Unfollowed(f"{cursor.peek()} stands in a type")
        return kind
