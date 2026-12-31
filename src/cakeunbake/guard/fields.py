"""The fields of a struct: how they are declared and which ones no code reads.

`padnames` finds the pads that their names admit. A pad can also take a name that sounds real. `Readers` finds those
once a tree is all source: a byte array, or a scalar that opens with a pad word, that nothing names was never read by
the original either, so its declaration lists what does touch it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from cakeunbake.guard.padnames import Member, holds_bytes, opens_as_pad
from cakeunbake.guard.source import closing_brace, definitions, depths, strip

STRUCT_OPEN = re.compile(r"\b(?:struct|union)\b[^;{}()=]*\{")


@dataclass(frozen=True)
class StructDef:
    """A struct or union with a body: its names (tag and typedef alias) and its span in the stripped code."""

    names: tuple[str, ...]
    start: int
    end: int


def struct_defs(code: str) -> list[StructDef]:
    """Every struct and union with a body in stripped code, nested ones included, with its tag and alias."""
    out: list[StructDef] = []
    for match in STRUCT_OPEN.finditer(code):
        close = closing_brace(code, match.end() - 1)
        names: list[str] = []
        tag = re.match(r"(?:struct|union)\s+(\w+)", match.group(0))
        if tag:
            names.append(tag.group(1))
        before = code[: match.start()]
        stmt = before[max(before.rfind(";"), before.rfind("}"), before.rfind("{")) + 1 :]
        end = close
        if re.search(r"\btypedef\b", stmt):
            alias = re.match(r"\}\s*(\w+)\s*;", code[close:])
            if alias:
                names.append(alias.group(1))
                end = close + alias.end()
        out.append(StructDef(tuple(names), match.start(), end))
    return out


DIRECTIVE = re.compile(r"^[ \t]*#(?:[^\n\\]|\\\n|\\.)*", re.M)
_BRACKETS = re.compile(r"\[([^\]]*)\]")
_ATTRIBUTE = re.compile(r"\b(?:__attribute__|__declspec|alignas|_Alignas)\s*\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)")
_ACCESS_LABEL = re.compile(r"\b(?:public|private|protected)\s*:(?!:)")
_FUNCTION_POINTER = re.compile(r"\(\s*\*+\s*(?:const\s+)?(\w+)\s*(\[\s*\])?\s*\)\s*\(")
_DECLARATOR = re.compile(
    r"(?P<type>.*?)(?P<name>[A-Za-z_]\w*)\s*(?P<array>(?:\[\s*\]\s*)*)(?::(?!:)[^:]*)?(?:=.*)?", re.S
)
_NOT_A_FIELD = re.compile(r"\s*(?:typedef|using|friend|template)\b")


def blank(match: re.Match[str]) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def _statement_members(text: str, at: int, union: bool) -> list[Member]:
    """The fields that one declaration of a struct body declares. A method and a macro line declare none."""
    if _NOT_A_FIELD.match(text):
        return []
    pointer = _FUNCTION_POINTER.search(text)
    if pointer:
        return [Member("(*)()", pointer.group(1), bool(pointer.group(2)), at + pointer.start(1), union)]
    if "(" in text:
        return []
    out: list[Member] = []
    base = ""
    offset = 0
    for piece in text.split(","):
        found = _DECLARATOR.fullmatch(piece.rstrip())
        if found:
            kind = found.group("type")
            if not base:
                base = kind.replace("*", " ").strip()
                if not base:
                    return []
            stars = "*" * kind.count("*")
            out.append(
                Member(
                    " ".join(base.split()) + stars,
                    found.group("name"),
                    bool(found.group("array")),
                    at + offset + found.start("name"),
                    union,
                )
            )
        offset += len(piece) + 1
    return out


def members(code: str) -> list[Member]:
    """Every field that the structs and unions of stripped code declare, each once, in the order written."""
    depth = depths(code)
    plain = DIRECTIVE.sub(blank, code)
    out: list[Member] = []
    for match in STRUCT_OPEN.finditer(code):
        open_at = match.end() - 1
        close = closing_brace(code, open_at)
        inside = depth[open_at] + 1
        # A nested body is blanked down to its opening brace: its own fields are read from its own struct.
        body = "".join(
            ch if depth[i] <= inside or ch == "\n" else " "
            for i, ch in enumerate(plain[open_at + 1 : close], open_at + 1)
        )
        for blanked in (_ATTRIBUTE, _ACCESS_LABEL):
            body = blanked.sub(blank, body)
        body = _BRACKETS.sub(lambda m: "[" + " " * len(m.group(1)) + "]", body)
        union = match.group(0).startswith("union")
        start = 0
        for stop in re.finditer(r"[;{]", body):
            piece = body[start : stop.start()]
            if stop.group(0) == "{" and "(" not in piece:
                continue  # A nested type: its own declarators follow the brace.
            if stop.group(0) == ";":
                out += _statement_members(piece, open_at + 1 + start, union)
            start = stop.end()
    return sorted(out, key=lambda m: m.at)


READERS_TAG = re.compile(r"@readers\s+(\w+(?:\s*,\s*\w+)*)")
_NAME = re.compile(r"[A-Za-z_]\w*")
_FILLED = re.compile(r"=\s*\{(?!\s*(?:0\s*,?\s*)?\})")
_INCLUDE_ASM = re.compile(r"\bINCLUDE_(?:ASM|RODATA|DATA)\s*\(")


class Readers:
    """What the whole tree reads, to tell a field from a pad with a borrowed name.

    A field is read when any code names it outside its own declaration. Only a tree that is all source can answer:
    while `complete` is false, or an INCLUDE_ASM stand in is left, a reader may still be assembly and nothing is
    called unread. Each file is read once, and only the files that hold a name in question are parsed.
    """

    def __init__(self, paths: Iterable[Path], complete: bool) -> None:
        self._paths = list(paths)
        self._complete = complete
        self._texts: dict[Path, str] | None = None
        self._code: dict[Path, str] = {}
        self._names: dict[Path, dict[str, int]] = {}
        self._read: dict[str, bool] = {}
        self._functions: dict[str, list[str]] | None = None
        self._filled: frozenset[str] | None = None
        self._defined: dict[str, int] = {}

    def _sources(self) -> dict[Path, str]:
        if self._texts is None:
            self._texts = {p: p.read_text(encoding="utf-8", errors="replace") for p in self._paths}
            if any(_INCLUDE_ASM.search(strip(t)) for t in self._texts.values() if "INCLUDE_" in t):
                self._complete = False
        return self._texts

    def _stripped(self, path: Path) -> str:
        if path not in self._code:
            self._code[path] = strip(self._sources()[path])
        return self._code[path]

    def _is_whole(self) -> bool:
        """True when every reader is source this run can read. The first read of the files may find that one is not."""
        if self._complete:
            self._sources()
        return self._complete

    def tree(self) -> list[tuple[Path, str, str]] | None:
        """Each file of the tree with its text and its stripped code, or None while a reader may still be assembly."""
        if not self._is_whole():
            return None
        return [(p, text, self._stripped(p)) for p, text in self._sources().items()]

    def reads(self, name: str) -> bool:
        """True when code of the tree names this field outside a struct body's own declarations."""
        if name not in self._read:
            word = re.compile(rf"\b{name}\b")
            self._read[name] = any(
                self._uses(p).get(name, 0) > 0 for p, t in self._sources().items() if name in t and word.search(t)
            )
        return self._read[name]

    def _uses(self, path: Path) -> dict[str, int]:
        """How often a file names each word, less the times it only declares a field of that name."""
        if path not in self._names:
            code = self._stripped(path)
            count: dict[str, int] = {}
            for m in _NAME.finditer(code):
                count[m.group(0)] = count.get(m.group(0), 0) + 1
            for member in members(code):
                count[member.name] -= 1
            self._names[path] = count
        return self._names[path]

    def _bodies(self) -> dict[str, list[str]]:
        """Each function the tree defines or declares, with the text of its definitions."""
        if self._functions is None:
            self._functions = {}
            for path in self._sources():
                code = self._stripped(path)
                for d in definitions(code):
                    bodies = self._functions.setdefault(d.name, [])
                    if d.body:
                        bodies.append(code[d.start : d.end])
        return self._functions

    def _data_types(self) -> frozenset[str]:
        """The words of every declaration that writes a value out in braces, and the types those types hold.

        The bytes of such a struct are in the source for anyone to read, so its fields hide nothing.
        """
        if self._filled is None:
            holds: dict[str, set[str]] = {}
            pending: set[str] = set()
            for path in self._sources():
                code = self._stripped(path)
                for d in struct_defs(code):
                    words = set(_NAME.findall(code[d.start : d.end]))
                    for name in d.names:
                        self._defined[name] = self._defined.get(name, 0) + 1
                        holds.setdefault(name, set()).update(words)
                for m in _FILLED.finditer(code):
                    start = max(code.rfind(ch, 0, m.start()) for ch in ";{}") + 1
                    pending |= set(_NAME.findall(code[start : m.start()]))
            seen: set[str] = set()
            while pending:
                name = pending.pop()
                if name not in seen:
                    seen.add(name)
                    pending |= holds.get(name, set()) - seen
            self._filled = frozenset(seen)
        return self._filled

    def _used(self, names: set[str]) -> bool:
        """True when the tree names one of these types anywhere but where it defines it. An unused type lays out
        nothing that a function could be graded on.
        """
        return any(
            sum(self._uses(p).get(n, 0) for p, t in self._sources().items() if n in t) > self._defined.get(n, 0)
            for n in names
        )

    def _proven(self, listed: list[str], names: set[str]) -> bool:
        """True when each listed reader is a function of the tree, and any body it has names the field or struct."""
        bodies = self._bodies()
        return bool(listed) and all(
            n in bodies and all(names & set(_NAME.findall(body)) for body in bodies[n]) for n in listed
        )

    def unread(self, text: str) -> list[Member]:
        """The byte arrays and pad worded scalars of a header's structs that no code reads and that list no proven
        `@readers`.
        """
        if not self._is_whole():
            return []
        code = strip(text)
        doubtful = (m for m in members(code) if (m.array and holds_bytes(m.type)) or opens_as_pad(m))
        found = [m for m in doubtful if not m.union and not self.reads(m.name)]
        if not found:
            return []
        defs = struct_defs(code)
        out: list[Member] = []
        for m in found:
            around = [d for d in defs if d.start < m.at < d.end]
            names = {n for d in around for n in d.names}
            if m.name.startswith("_") and any(n.startswith("_") for n in names):
                continue  # C keeps such names for its own library: this is `_reent` or `__sFILE`, not a guess.
            given = any(_FILLED.search(code[d.end : _statement_end(code, d.end)]) for d in around)
            if given or names & self._data_types() or not self._used(names):
                continue
            if not self._proven(_listed_readers(text, m.at), {m.name, *names}):
                out.append(m)
        return out


def _statement_end(code: str, at: int) -> int:
    """The end of the declaration that a struct body belongs to, far enough to see a value it is given."""
    end = code.find(";", at)
    return end if end >= 0 else len(code)


def field_note(text: str, at: int) -> str:
    """A field's own words: the rest of its line, and the comment right above it."""
    line = text.rfind("\n", 0, at) + 1
    end = text.find("\n", at)
    note = text[at : end if end >= 0 else len(text)]
    above = text[:line].rstrip()
    opened = above.rfind("/*")
    if above.endswith("*/") and not above[above.rfind("\n", 0, opened) + 1 : opened].strip():
        note += above[opened:]
    else:
        for previous in reversed(above.splitlines()):
            if not previous.lstrip().startswith("//"):
                break
            note += previous
    return note


def _listed_readers(text: str, at: int) -> list[str]:
    """The functions a field's own comment lists after `@readers`."""
    found = READERS_TAG.search(field_note(text, at))
    return re.split(r"\s*,\s*", found.group(1)) if found else []
