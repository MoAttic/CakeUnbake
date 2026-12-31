"""The check that a slot a header declares dead is never touched.

A field tagged `@unread` in its comment is judged here, whatever struct holds it and however the struct is passed.
It is cleared only when all of these hold, and every doubt is a refusal with its reason:

- the tree is all source, so no reader is still assembly,
- the struct is named, defined once, and neither the struct nor the field is a union or written inside another,
- the field is alone on its line, no code names it, and no named array stands right before it,
- no code casts a pointer of the type to bytes or to a number,
- its offset follows from the type definitions of the tree (`guard/layout.py`),
- in every ROM, no function that can hold the struct has a load, store or address at that offset, and no code forms
  an address inside the slot of a declared object (`guard/romcheck.py`).

A function can hold the struct when it names the type, or a field, global or function declared with it. A callee of
one of these that takes a `void *` or byte pointer counts too, and so does every caller of one that some ROM map does
not hold. The check does not follow a pointer any further, an offset computed in a register, DMA, or a whole struct
copy or clear.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from cakeunbake.guard.fields import DIRECTIVE, Readers, blank, field_note, members, struct_defs
from cakeunbake.guard.layout import Layouts, Unproven
from cakeunbake.guard.padnames import Member
from cakeunbake.guard.romcheck import Roms
from cakeunbake.guard.source import Definition, definitions, line_of, strip
from cakeunbake.project import Project

UNREAD_TAG = re.compile(r"@unread\b")
_BYTE_BITS = 8

_NAME = re.compile(r"[A-Za-z_]\w*")
_BITS = (
    r"(?:(?:unsigned|signed)\s+)?(?:u8|s8|u16|s16|u32|s32|u64|s64|char|short|int|long|uintptr_t|intptr_t|uint8_t"
    r"|int8_t|uint16_t|int16_t|uint32_t|int32_t|byte|unsigned|signed)"
)
_BYTE_CAST = re.compile(
    rf"\(\s*(?:(?:const|volatile)\s+)*{_BITS}(?:\s*\*)*\s*\)[\s(&]*"
    r"(?:[A-Za-z_]\w*(?:\s*\[[^\]]*\])*\s*(?:->|\.)\s*)*(?P<name>[A-Za-z_]\w*)(?:\s*\[[^\]]*\])*(?!\s*(?:->|\.|\[|\w))"
)
_RAW_PARAMETER = re.compile(r"\b(?:void|u8|s8|char|uintptr_t)\s*\*")
_LOCAL_POINTER = re.compile(r"\b([A-Za-z_]\w*)\s*\*[\s*]*(?:const\s+)?([A-Za-z_]\w*)")
_ALIAS = re.compile(r"\btypedef\s+(?:struct\s+)?([A-Za-z_]\w*)\s+([A-Za-z_]\w*)\s*;")
_FILE_SCOPE = re.compile(
    r"\s*(?:(?:extern|static|const|volatile)\s+)*(?:struct\s+)?(?P<type>[A-Za-z_]\w*)\b"
    r"(?P<stars>[\s*]+)(?P<name>[A-Za-z_]\w*)\s*(?P<rest>.*)",
    re.S,
)


@dataclass(frozen=True)
class _Cast:
    """A cast to bytes or a number: what it casts, where, and the pointers its function declares."""

    name: str
    at: str
    local: frozenset[tuple[str, str]]


@dataclass(frozen=True)
class _Declared:
    """A name declared with these type words. A whole object is a global declared without a star."""

    types: frozenset[str]
    name: str
    whole: bool = False


@dataclass
class _Tree:
    """What the slots ask of the stripped code of the tree, read once."""

    layouts: Layouts
    functions: list[tuple[Definition, frozenset[str]]] = field(default_factory=list)
    structs: list[frozenset[str]] = field(default_factory=list)
    aliases: list[tuple[str, str]] = field(default_factory=list)
    declared: list[_Declared] = field(default_factory=list)
    casts: list[_Cast] = field(default_factory=list)

    def read(self, path: str, code: str) -> None:
        self.structs += [frozenset(d.names) for d in struct_defs(code)]
        self.aliases += _ALIAS.findall(code)
        self.declared += [_Declared(frozenset(_NAME.findall(m.type)), m.name) for m in members(code)]
        spans = []
        for d in definitions(code):
            self.declared.append(_Declared(frozenset(_NAME.findall(d.header_text)), d.name))
            if d.body:
                body = code[d.start : d.end]
                self.functions.append((d, frozenset(_NAME.findall(body))))
                spans.append((d.start, d.end, frozenset(_LOCAL_POINTER.findall(body))))
        self.declared += _globals(code)
        for cast in _BYTE_CAST.finditer(code):
            local = next((found for start, end, found in spans if start <= cast.start() < end), frozenset())
            self.casts.append(_Cast(cast.group("name"), f"{path}:{line_of(code, cast.start())}", local))


def _globals(code: str) -> list[_Declared]:
    """The globals that the statements outside every brace declare."""
    out: list[_Declared] = []
    depth = 0
    for piece in re.split(r"([{};])", DIRECTIVE.sub(blank, code)):
        if piece == "{":
            depth += 1
        elif piece == "}":
            depth -= 1
        elif not depth:
            found = _FILE_SCOPE.match(piece)
            if found and not found.group("rest").startswith("("):
                whole = "*" not in found.group("stars")
                out.append(_Declared(frozenset({found.group("type")}), found.group("name"), whole))
    return out


class Slots:
    """Judges the tagged fields of a project's headers."""

    def __init__(self, project: Project, readers: Readers) -> None:
        self._readers = readers
        self._root = project.root
        self._roms = Roms(project)
        self._tree: _Tree | None = None
        self._users: dict[frozenset[str], tuple[set[str], set[str]] | str] = {}

    def judge(self, text: str) -> dict[int, str]:
        """Each line of a header that tags a field `@unread`, with why it is refused, or "" when it is cleared."""
        if not UNREAD_TAG.search(text):
            return {}
        code = strip(text)
        fields = members(code)
        out: dict[int, str] = {}
        for member in fields:
            if UNREAD_TAG.search(field_note(text, member.at)):
                line = line_of(code, member.at)
                try:
                    self._prove(code, fields, member, line)
                except Unproven as refusal:
                    out[line] = str(refusal)
                else:
                    out[line] = ""
        return out

    def _read(self) -> _Tree:
        if self._tree is None:
            read = self._readers.tree()
            if read is None:
                raise Unproven("code is still assembly, so a reader of the slot may still be missing")
            long_bytes = self._roms.console().abi.long_bits // _BYTE_BITS
            tree = _Tree(Layouts([code for _, code in read], long_bytes))
            for path, code in read:
                tree.read(path.relative_to(self._root).as_posix(), code)
            self._tree = tree
        return self._tree

    def _prove(self, code: str, fields: list[Member], member: Member, line: int) -> None:
        tree = self._read()
        if sum(line_of(code, other.at) == line for other in fields) > 1:
            raise Unproven("another field shares its line")
        around = [d for d in struct_defs(code) if d.start < member.at < d.end]
        if len(around) != 1:
            raise Unproven("its struct is written inside another struct")
        owner = around[0]
        if member.union or not owner.names:
            raise Unproven("its struct is a union or has no name")
        if self._readers.reads(member.name):
            raise Unproven(f"code names {member.name}")
        before = [f for f in fields if owner.start < f.at < member.at]
        if before and before[-1].array and self._readers.reads(before[-1].name):
            raise Unproven(f"the array {before[-1].name} stands before it and an index past its end reaches it")
        reached, objects = self._who_holds(tree, frozenset(owner.names))
        shape = tree.layouts.shape(owner.names[0])
        slot = next((f for f in shape.fields if f.name == member.name), None)
        if slot is None:
            raise Unproven("the layout of its struct does not hold the field")
        self._roms.check_offset(reached, slot.offset, slot.size)
        for name in sorted(objects):
            self._roms.check_object(name, slot.offset, slot.size, shape.size)

    def _who_holds(self, tree: _Tree, owner: frozenset[str]) -> tuple[set[str], set[str]]:
        """The functions that can hold the struct and the global objects of it, worked out once per struct."""
        if owner not in self._users:
            try:
                names = _aliases(tree, set(owner))
                defined = sum(bool(names & other) for other in tree.structs)
                if defined != 1:
                    raise Unproven(f"the type is defined {defined} times in the tree")
                declared = [d for d in tree.declared if d.types & names]
                holders = {d.name for d in declared}
                _no_byte_casts(tree, names, holders)
                self._users[owner] = (self._reach(tree, names | holders), {d.name for d in declared if d.whole})
            except Unproven as refusal:
                self._users[owner] = str(refusal)
        known = self._users[owner]
        if isinstance(known, str):
            raise Unproven(known)
        return known

    def _reach(self, tree: _Tree, words: set[str]) -> set[str]:
        """The functions whose compiled code may hold a pointer to the struct."""
        reached = {d.name for d, used in tree.functions if used & words}
        called = {name for d, used in tree.functions if d.name in reached for name in used}
        reached |= {d.name for d, _ in tree.functions if d.name in called and _RAW_PARAMETER.search(d.params)}
        pending = sorted(reached)
        while pending:
            name = pending.pop()
            held, versions = self._roms.versions_holding(name)
            if held == versions:
                continue
            callers = {d.name for d, used in tree.functions if name in used and d.name != name}
            if not held and not callers:
                raise Unproven(f"{name} can hold the struct and no ROM map or caller says where its code is")
            pending += sorted(callers - reached)
            reached |= callers
        return reached


def _aliases(tree: _Tree, names: set[str]) -> set[str]:
    """The names of the type with every `typedef` of one of them, followed to the end."""
    while more := {alias for base, alias in tree.aliases if base in names and alias not in names}:
        names |= more
    return names


def _no_byte_casts(tree: _Tree, names: set[str], holders: set[str]) -> None:
    """Refuse a cast of a pointer of the type to bytes or to a number: what it reaches is not known."""
    for cast in tree.casts:
        if cast.name in holders or any(kind in names and name == cast.name for kind, name in cast.local):
            raise Unproven(f"a byte cast of the type stands at {cast.at}")
