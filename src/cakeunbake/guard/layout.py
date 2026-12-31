"""Where a field sits in its struct, as a MIPS compiler with 32 bit pointers lays it out.

The answer comes from the type definitions of the tree alone. Anything this cannot read for certain raises
`Unproven`: a bitfield, an attribute, a conditional inside a body, an unknown type or size, or two definitions of one
name that disagree.
"""

from __future__ import annotations

import ast
import operator
import re
from collections.abc import Callable
from dataclasses import dataclass

from cakeunbake.guard.fields import DIRECTIVE, blank, struct_defs
from cakeunbake.guard.source import closing_brace

POINTER = 4


def _builtin_sizes(long_bytes: int) -> dict[str, int]:
    """The bytes of each arithmetic type name a console tree uses, with the bytes its compiler gives a `long`."""
    sizes = {"char": 1, "uchar": 1, "u_char": 1, "byte": 1, "short": 2, "ushort": 2, "u_short": 2}
    sizes |= dict.fromkeys(("int", "uint", "u_int", "size_t", "float"), 4)
    sizes |= dict.fromkeys(("long", "ulong", "u_long"), long_bytes)
    sizes |= {"long long": 8, "double": 8}
    for bits in (8, 16, 32, 64):
        for stem in ("u", "s", "vu", "vs"):
            sizes[f"{stem}{bits}"] = bits // 8
        sizes |= {f"{stem}{bits}_t": bits // 8 for stem in ("int", "uint")}
    return sizes | {"f32": 4, "f64": 8, "intptr_t": 4, "uintptr_t": 4}


_QUALIFIERS = frozenset({"const", "volatile", "static", "struct", "union", "enum"})
_TYPEDEF = re.compile(
    r"\btypedef\s+(?P<base>[A-Za-z_][\w \t\n]*?)(?P<stars>[\s*]+)(?P<name>[A-Za-z_]\w*)\s*(?P<dims>(?:\[[^\]]*\]\s*)*);"
)
_TYPEDEF_POINTER = re.compile(r"\btypedef\b[^;{}]*?\(\s*\*\s*(\w+)\s*\)\s*\(")
_ENUM = re.compile(r"\benum\b\s*(?P<tag>\w+)?\s*\{")
_DEFINE = re.compile(r"[ \t]*#[ \t]*define[ \t]+(\w+)[ \t]+(.+?)[ \t]*")
_DECLARATOR = re.compile(r"(?P<head>.*?)(?P<name>[A-Za-z_]\w*)\s*(?P<dims>(?:\[[^\]]*\]\s*)*)", re.S)
_POINTER_FIELD = re.compile(r"\(\s*\*+\s*(?:const\s+)?(\w+)\s*(?P<dims>(?:\[[^\]]*\]\s*)*)\)\s*\(")
_OPERATORS: dict[type[ast.operator], Callable[[int, int], int]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.LShift: operator.lshift,
}


class Unproven(Exception):
    """Why something about a slot cannot be shown."""


@dataclass(frozen=True)
class Field:
    name: str
    offset: int
    size: int


@dataclass(frozen=True)
class Shape:
    size: int
    align: int
    fields: tuple[Field, ...] = ()


class Layouts:
    """The sizes of the types that a tree defines. `files` is each file's stripped code."""

    def __init__(self, files: list[str], long_bytes: int) -> None:
        self._sizes = _builtin_sizes(long_bytes)
        self._bodies: dict[str, list[tuple[bool, str]]] = {}
        self._aliases: dict[str, set[tuple[str, int, str]]] = {}
        self._enums: set[str] = set()
        self._defines: dict[str, set[str]] = {}
        self._shapes: dict[str, Shape | None] = {}
        for code in files:
            self._read(code)

    def _read(self, code: str) -> None:
        for directive in DIRECTIVE.finditer(code):
            found = _DEFINE.fullmatch(directive.group(0))
            if found:
                self._defines.setdefault(found.group(1), set()).add(found.group(2))
        plain = DIRECTIVE.sub(blank, code)
        for d in struct_defs(code):
            opened = code.index("{", d.start)
            union = code.startswith("union", d.start)
            body = code[opened + 1 : closing_brace(code, opened)]
            for name in d.names:
                self._bodies.setdefault(name, []).append((union, body))
        for found in _TYPEDEF.finditer(plain):
            base = _base(found.group("base").split())
            alias = (base, found.group("stars").count("*"), found.group("dims").strip())
            if base != found.group("name") or alias[1] or alias[2]:
                self._aliases.setdefault(found.group("name"), set()).add(alias)
        for found in _TYPEDEF_POINTER.finditer(plain):
            self._aliases.setdefault(found.group(1), set()).add(("void", 1, ""))
        for found in _ENUM.finditer(plain):
            if found.group("tag"):
                self._enums.add(found.group("tag"))
            tail = re.match(r"\}\s*(\w+)\s*;", plain[closing_brace(plain, found.end() - 1) :])
            if tail:
                self._enums.add(tail.group(1))

    def shape(self, name: str) -> Shape:
        """The size, alignment and fields of a named type."""
        if name in self._sizes:
            return Shape(self._sizes[name], self._sizes[name])
        if name in self._shapes:
            known = self._shapes[name]
            if known is None:
                raise Unproven(f"the type {name} holds itself")
            return known
        self._shapes[name] = None
        try:
            found = [self._body(union, body) for union, body in self._bodies.get(name, [])]
            found += [self._alias(*alias) for alias in sorted(self._aliases.get(name, set()))]
            if name in self._enums:
                found.append(Shape(4, 4))
            if not found:
                raise Unproven(f"the size of {name} is not known")
            if any(other != found[0] for other in found):
                raise Unproven(f"the type {name} is defined in ways that disagree")
        except Unproven:
            del self._shapes[name]
            raise
        self._shapes[name] = found[0]
        return found[0]

    def _alias(self, base: str, stars: int, dims: str) -> Shape:
        one = Shape(POINTER, POINTER) if stars else self.shape(base)
        return Shape(one.size * self._count(dims), one.align, one.fields)

    def _number(self, text: str, seen: frozenset[str] = frozenset()) -> int:
        def walk(node: ast.expr) -> int:
            if isinstance(node, ast.Constant) and type(node.value) is int:
                return node.value
            if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
                return _OPERATORS[type(node.op)](walk(node.left), walk(node.right))
            if isinstance(node, ast.Name) and node.id not in seen and len(self._defines.get(node.id, ())) == 1:
                return self._number(next(iter(self._defines[node.id])), seen | {node.id})
            raise Unproven(f"the array size {text.strip()} is not a plain number")

        cleaned = re.sub(r"\b(0[xX][0-9a-fA-F]+|\d+)[uUlL]+\b", r"\1", text).replace("/", "//")
        try:
            tree = ast.parse(cleaned.strip(), mode="eval")
        except SyntaxError:
            raise Unproven(f"the array size {text.strip()} is not a plain number") from None
        return walk(tree.body)

    def _count(self, dims: str) -> int:
        count = 1
        for one in re.findall(r"\[([^\]]*)\]", dims):
            count *= self._number(one)
        return count

    def _body(self, union: bool, body: str) -> Shape:
        if DIRECTIVE.search(body):
            raise Unproven("a preprocessor line stands inside a struct body")
        fields: list[Field] = []
        end = 0
        widest = 1
        for statement in _statements(body):
            for name, shape in self._members(statement):
                widest = max(widest, shape.align)
                offset = 0 if union else (end + shape.align - 1) // shape.align * shape.align
                end = max(end, shape.size) if union else offset + shape.size
                if name:
                    fields.append(Field(name, offset, shape.size))
                else:
                    fields += [Field(f.name, offset + f.offset, f.size) for f in shape.fields]
        return Shape((end + widest - 1) // widest * widest, widest, tuple(fields))

    def _members(self, statement: str) -> list[tuple[str, Shape]]:
        """The fields of one declaration, each with its shape. An unnamed struct or union member has no name."""
        if re.search(r"__attribute__|__declspec|alignas|_Alignas", statement):
            raise Unproven("an attribute changes the layout")
        if "{" in statement:
            opened = statement.index("{")
            close = closing_brace(statement, opened)
            head, inner, rest = statement[:opened], statement[opened + 1 : close], statement[close + 1 :]
            words = head.split()
            one = Shape(4, 4) if "enum" in words else self._body("union" in words, inner)
            if not rest.strip():
                return [] if "enum" in words else [("", one)]
            return [self._declare(piece, one) for piece in rest.split(",")]
        pointer = _POINTER_FIELD.search(statement)
        if pointer:
            return [(pointer.group(1), Shape(POINTER * self._count(pointer.group("dims")), POINTER))]
        if ":" in statement:
            raise Unproven("a bitfield stands in the struct")
        pieces = statement.split(",")
        first = _DECLARATOR.fullmatch(pieces[0].strip())
        if not first:
            raise Unproven(f"the declaration {statement.strip()} cannot be read")
        base = _base(re.findall(r"\w+", first.group("head")))
        out = []
        for index, piece in enumerate(pieces):
            stars = piece.count("*") if index else first.group("head").count("*")
            one = Shape(POINTER, POINTER) if stars else self.shape(base)
            out.append(self._declare(piece, one))
        return out

    def _declare(self, piece: str, one: Shape) -> tuple[str, Shape]:
        found = _DECLARATOR.fullmatch(piece.strip())
        if not found:
            raise Unproven(f"the declarator {piece.strip()} cannot be read")
        if "*" in found.group("head"):
            one = Shape(POINTER, POINTER)
        return found.group("name"), Shape(one.size * self._count(found.group("dims")), one.align, one.fields)


def _base(words: list[str]) -> str:
    """The one name that sizes a type written as these words: no qualifier, no sign, and no `int` after another."""
    signs = {prefix + "signed" for prefix in ("", "un")}
    kept = [w for w in words if w not in _QUALIFIERS | signs]
    if kept[-1:] == ["int"] and len(kept) > 1:
        kept = kept[:-1]
    return " ".join(kept) or ("int" if signs & set(words) else "")


def _statements(body: str) -> list[str]:
    """The declarations of a struct body, cut at each `;` outside a nested body."""
    out: list[str] = []
    level = 0
    start = 0
    for i, ch in enumerate(body):
        level += {"{": 1, "}": -1}.get(ch, 0)
        if ch == ";" and not level:
            out.append(body[start:i])
            start = i + 1
    return [s for s in out if s.strip()]
