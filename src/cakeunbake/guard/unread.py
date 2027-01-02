"""The proof that code never reaches a range of bytes that a header declares unread.

A range is a field named `unread` and its offset in hexadecimal, such as `u8 unread634[4]`, with `@unread` in its
comment. It is cleared only when the C source of the whole tree shows that nothing reaches it, and every doubt is a
refusal with its reason:

- the tree is all source, and the source of every mapped code unit is read, the SDK too,
- the struct is named, defined once in each edition, and neither the struct nor the field is a union or written inside
  another,
- no code names the field, and its name tells its true offset (`guard/layout.py`),
- no pointer to the struct, or to a struct that holds it, is read as bytes, as a number or as another struct with a
  field there, and none leaves the C code of the tree (`guard/cflow`),
- no index or pointer step leaves the field beside it,
- every pointer to the struct gets its value from code of the tree, but for the parameters of a dead function: one
  that nothing names, whose symbol is local and whose address no number or second name gives (`guard/cflow/dead.py`),
  in a tree that holds the source of all its data,
- code names every global object of the struct, and no number or second name points inside one (`guard/objects.py`).

The proof reads no dump, so it gives the same answer in every checkout.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable

from cakeunbake import plugin
from cakeunbake.guard.cflow.program import Program
from cakeunbake.guard.cflow.reach import Reach
from cakeunbake.guard.cflow.sources import WAY
from cakeunbake.guard.editions import Unproven
from cakeunbake.guard.fields import Readers, StructDef, field_note, members, struct_defs
from cakeunbake.guard.layout import BYTE_BITS, Field, Layouts
from cakeunbake.guard.objects import Objects
from cakeunbake.guard.padnames import Member, is_unread_name
from cakeunbake.guard.source import Hit, line_of, strip
from cakeunbake.guard.units import unseen_data
from cakeunbake.language import for_path
from cakeunbake.plugin import PluginError
from cakeunbake.project import Project

UNREAD_TAG = re.compile(r"@unread\b")
PAD_RULE = "structure.header-pad-struct"
_WAY = re.compile(rf"{WAY}\d+")
_ASM_INCLUDE = re.compile(r'^[ \t]*#[ \t]*include[ \t]*["<]asm/', re.M)


class _Tree:
    """What the slots ask of the whole tree, read once."""

    def __init__(self, project: Project, readers: Readers) -> None:
        read = readers.tree()
        if read is None:
            raise Unproven("code is still assembly, so a reader of the slot may still be missing")
        files = [(path.relative_to(project.root).as_posix(), text, code) for path, text, code in read]
        source = [one for one in files if _is_c(one[0])]
        include = [one.relative_to(project.root).as_posix() for one in project.include]
        assembly = [(path, text) for path, text, _ in files if not _is_c(path)]
        objects = Objects(project, [code for _, _, code in files])
        program = Program(source, assembly, _entry(project, source, objects), include)
        self.layouts = Layouts([one.code for one in program.sources.files], _long_bytes(project))
        self.reach = Reach(program, self.layouts, readers.reads, objects.stranger)
        self.defined = Counter(name for _, _, code in source for name in _defined(code))
        """How many files define each struct."""


class Slots:
    """Judges the tagged fields of a project's headers. `missing` names a code unit whose source is not here."""

    def __init__(self, project: Project, readers: Readers, missing: str = "") -> None:
        self._project = project
        self._missing = missing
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
            return _WAY.sub("", str(refusal))
        return ""

    def _read(self) -> _Tree:
        if self._tree is None:
            try:
                if self._missing:
                    raise Unproven(f"the source of the code unit {self._missing} is not here")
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
        if tree.defined[owner] != 1:
            raise Unproven(f"the type is defined in {tree.defined[owner]} files of the tree")
        editions = tree.layouts.editions(owner)
        if any(tree.layouts.bodies(owner, build) != 1 for build in editions):
            raise Unproven("the type is defined more than once in one edition")
        slots = [one for shape in editions.values() for one in shape.fields if one.name == member.name]
        if not slots:
            raise Unproven("the layout of its struct does not hold the field")
        name = next((unread_name(one) for one in slots if unread_name(one) != member.name), "")
        if name:
            raise Unproven(f"an unread range is named by its offset in every edition that has it, so call it {name}")
        tree.reach.refuse(owner, member.name)


def _defined(code: str) -> set[str]:
    """The names of the structs that a file defines."""
    return {name for one in struct_defs(code) for name in one.names}


def _entry(project: Project, source: list[tuple[str, str, str]], objects: Objects) -> Callable[[str], str]:
    """How a function that the tree never names may be entered. Data that is not in the tree may name any."""
    data = unseen_data(project)
    unseen = f"the source of the data unit {data} is not here" if data else ""
    taken = next((path for path, text, _ in source if _ASM_INCLUDE.search(text)), "")
    if taken and not unseen:
        unseen = f"{taken} includes assembly that is not here"
    return (lambda _: unseen) if unseen else objects.entry


def _long_bytes(project: Project) -> int:
    """The bytes that the compiler of the console gives a `long`."""
    try:
        return plugin.load(project.console).abi.long_bits // BYTE_BITS
    except PluginError as error:
        raise Unproven(str(error)) from error


def _is_c(path: str) -> bool:
    """True for a file of a language with headers. The others are assembly."""
    owner = for_path(path)
    return owner is not None and bool(owner.headers)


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
