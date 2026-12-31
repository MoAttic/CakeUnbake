"""The proof that code never reaches a range of bytes that a header declares unread.

A range is a field named `unread` and its offset in hexadecimal, such as `u8 unread634[4]`, with `@unread` in its
comment. It is cleared only when the C source of the whole tree shows that nothing reaches it, and every doubt is a
refusal with its reason:

- the tree is all source, so no reader is still assembly,
- the struct is named, defined once, and neither the struct nor the field is a union or written inside another,
- no code names the field, and its name tells its true offset (`guard/layout.py`),
- no pointer to the struct, or to a struct that holds it, is read as bytes, as a number or as another struct with a
  field there, and none leaves the C code of the tree (`guard/cflow`),
- no index or pointer step leaves the field beside it.

The proof reads no dump, so it gives the same answer in every checkout.
"""

from __future__ import annotations

import re

from cakeunbake import plugin
from cakeunbake.guard.cflow.program import Program
from cakeunbake.guard.cflow.reach import Reach
from cakeunbake.guard.fields import Readers, StructDef, field_note, members, struct_defs
from cakeunbake.guard.layout import BYTE_BITS, Field, Layouts, Unproven
from cakeunbake.guard.padnames import Member, is_unread_name
from cakeunbake.guard.source import Hit, line_of, strip
from cakeunbake.plugin import PluginError
from cakeunbake.project import Project

UNREAD_TAG = re.compile(r"@unread\b")
PAD_RULE = "structure.header-pad-struct"
_ASSEMBLY = frozenset({".s", ".asm", ".vsm", ".inc"})


class _Tree:
    """What the slots ask of the whole tree, read once."""

    def __init__(self, project: Project, readers: Readers) -> None:
        read = readers.tree()
        if read is None:
            raise Unproven("code is still assembly, so a reader of the slot may still be missing")
        try:
            long_bytes = plugin.load(project.console).abi.long_bits // BYTE_BITS
        except PluginError as error:
            raise Unproven(str(error)) from error
        files = [(path.relative_to(project.root).as_posix(), code) for path, code in read]
        source = [one for one in files if not one[0].lower().endswith(tuple(_ASSEMBLY))]
        self.layouts = Layouts([code for _, code in source], long_bytes)
        program = Program(source, [one for one in files if one not in source])
        self.reach = Reach(program, self.layouts, readers.reads)
        self._types = program.world.types
        self.defined: dict[str, int] = {}
        for _, code in source:
            for one in struct_defs(code):
                for name in {self.core(n) for n in one.names}:
                    self.defined[name] = self.defined.get(name, 0) + 1

    def core(self, name: str) -> str:
        """The one name of a struct, whichever of its names this is."""
        return self._types.named(name).base


class Slots:
    """Judges the tagged fields of a project's headers."""

    def __init__(self, project: Project, readers: Readers) -> None:
        self._project = project
        self._readers = readers
        self._tree: _Tree | str | None = None

    def judge(self, text: str) -> dict[int, str]:
        """Each line of a header that tags a field `@unread`, with why it is refused, or "" when it is cleared."""
        if not UNREAD_TAG.search(text):
            return {}
        code = strip(text)
        lines: dict[int, list[Member]] = {}
        for member in members(code):
            lines.setdefault(line_of(code, member.at), []).append(member)
        tagged = {
            n: found for n, found in lines.items() if any(UNREAD_TAG.search(field_note(text, m.at)) for m in found)
        }
        return {line: self._judge_line(code, found) for line, found in tagged.items()}

    def _judge_line(self, code: str, found: list[Member]) -> str:
        """Why the ranges of one line are refused, or "". A field that code names may share the line of a range."""
        named = [m for m in found if is_unread_name(m.name) or not self._readers.reads(m.name)]
        try:
            for member in named or found:
                self._prove(code, member)
        except Unproven as refusal:
            return str(refusal)
        return ""

    def _read(self) -> _Tree:
        if self._tree is None:
            try:
                self._tree = _Tree(self._project, self._readers)
            except Unproven as refusal:
                self._tree = str(refusal)
        if isinstance(self._tree, str):
            raise Unproven(self._tree)
        return self._tree

    def _prove(self, code: str, member: Member) -> None:
        tree = self._read()
        if self._readers.reads(member.name):
            raise Unproven(f"code names {member.name}")
        owner = _owner(code, member)
        if tree.defined.get(tree.core(owner)) != 1:
            raise Unproven(f"the type is defined {tree.defined.get(tree.core(owner), 0)} times in the tree")
        slot = next((f for f in tree.layouts.shape(owner).fields if f.name == member.name), None)
        if slot is None:
            raise Unproven("the layout of its struct does not hold the field")
        name = unread_name(slot)
        if member.name != name:
            raise Unproven(f"an unread range is named by its offset, so call it {name}")
        tree.reach.refuse(owner, slot)


def unread_name(slot: Field) -> str:
    """The one name of an unread range: its byte offset, and the first bit of a bitfield that starts inside a byte."""
    return f"unread{slot.offset:X}" + (f"_{slot.bit}" if slot.bit else "")


def _owner(code: str, member: Member) -> str:
    """The name of the struct around a field that stands in one struct alone."""
    around: list[StructDef] = [d for d in struct_defs(code) if d.start < member.at < d.end]
    if len(around) != 1:
        raise Unproven("its struct is written inside another struct")
    if member.union or not around[0].names:
        raise Unproven("its struct is a union or has no name")
    return around[0].names[0]


def judged_pads(text: str, pads: list[Hit], slots: Slots | None) -> list[tuple[Hit, str]]:
    """The pads of a header that still count, each with why its `@unread` is refused, or "" when it has none.

    A cleared line hides no field and drops out. A refused tag counts even where no other rule finds a pad, since a
    field that code touches is never unread.
    """
    judged = {} if slots is None else slots.judge(text)
    code = strip(text).splitlines()
    out = [(h, judged.get(h.line, "")) for h in pads if judged.get(h.line) != ""]
    found = {h.line for h in pads}
    for line, refusal in judged.items():
        if refusal and line not in found:
            out.append((Hit(PAD_RULE, line, code[line - 1].strip()), refusal))
    return out
