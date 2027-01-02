"""Reads a whole tree of C code into one graph of its pointers."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from cakeunbake.guard.cflow.calls import Calls
from cakeunbake.guard.cflow.dead import Mentions
from cakeunbake.guard.cflow.graph import FIELD, GLOBAL, PARAMETER, RETURN
from cakeunbake.guard.cflow.pools import Tree, split_objects
from cakeunbake.guard.cflow.sources import File, Readings, Sources
from cakeunbake.guard.cflow.statements import Statements
from cakeunbake.guard.cflow.tokens import Cursor, Unfollowed, tokenize
from cakeunbake.guard.cflow.types import FUNCTION, NOTHING, UNKNOWN, CType, TypeReader, TypeTable
from cakeunbake.guard.cflow.world import Scope, Signature, World
from cakeunbake.guard.fields import blank
from cakeunbake.guard.source import Definition, definitions

_WORD = re.compile(r"[A-Za-z_]\w*")
_LINKAGE = re.compile(r'\bextern\s*"[^"]*"\s*\{?')
_END = frozenset({";"})
_ATTRIBUTE = re.compile(r"\b__attribute__\s*\(\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)\)")
_TYPEDEF = "typedef"


@dataclass
class _Names:
    """The globals and functions that one file sees: its own `static` ones, then those its includes declare."""

    path: str
    sources: Sources
    declared: Mapping[str, Mapping[str, list[tuple[int, CType]]]]
    functions: dict[str, Signature] = field(default_factory=dict)
    private: dict[str, tuple[int, CType]] = field(default_factory=dict)
    turn: int = 0
    turns: int = 1
    named: set[str] = field(default_factory=set)

    def get(self, name: str) -> tuple[int, CType] | None:
        """The node and type of a global. Which declaration a file sees must be certain.

        A file may give a global one type in each version. `turn` says which of them this reading takes, and `turns`
        how many there are.
        """
        self.named.add(name)
        among = self.declared.get(name)
        if name in self.private or among is None:
            return self.private.get(name)
        ways = list(among.values())
        found = 0
        if any(way != ways[0] for way in ways):
            nearest = self.sources.nearest(self.path, {path: n for n, path in enumerate(among)})
            if nearest is None:
                raise Unfollowed(f"{name} has several types and no include says which")
            found = nearest
        self.turns = max(self.turns, len(ways[found]))
        return ways[found][self.turn % len(ways[found])]


class Program:
    """The pointers of a tree. `files` is each C file with its text and stripped code, `assembly` each other source.

    `entry` says how a function that the tree never names may still be entered, or gives an empty string.
    """

    def __init__(
        self,
        files: list[tuple[str, str, str]],
        assembly: list[tuple[str, str]],
        entry: Callable[[str], str],
        include: Sequence[str] = (),
    ) -> None:
        self.world = World(TypeTable())
        self.graph = self.world.graph
        self.lost: list[tuple[frozenset[str], str]] = []
        """The words of each piece of code that could not be followed, and where it stands."""
        self._assembly: dict[str, str] = {}
        self._homes: dict[str, set[str]] = {}
        """The files of each function with a body."""
        self.sources = Sources(files, include)
        self._declared: dict[str, dict[str, list[tuple[int, CType]]]] = {}
        self._names = {
            file.path: _Names(file.path, self.sources, self._declared, named=self.world.named)
            for file in self.sources.files
        }
        for one in self.sources.files:
            self._split(one)
        self._read_types()
        for one in self.sources.files:
            self._declare_functions(one)
        for one in self.sources.files:
            self._declare(one)
        for one in self.sources.files:
            self._read_file(one)
        self._read_assembly(assembly)
        self.dead = self._dead([text for _, text, _ in files], [text for _, text in assembly], entry)
        """The functions that nothing can enter, by the name their nodes carry."""
        self._close()

    # Text.

    def _split(self, file: File) -> None:
        """Set the function bodies of a file apart from its declarations."""
        code = _ATTRIBUTE.sub(blank, file.code)
        kept: list[str] = []
        start = 0
        for one in definitions(code):
            if one.body and one.start >= start:
                file.bodies.append(one)
                kept.append(code[start : one.start])
                start = one.end
        kept.append(code[start:])
        for part in kept:
            for one_text in dict.fromkeys(" ".join(s) for s in self._cut(file, Readings(_LINKAGE.sub(" ", part), {}))):
                file.statements += self._cut(file, self.sources.readings(file, one_text))

    def _cut(self, file: File, readings: Readings) -> list[list[str]]:
        """The declarations of each way to read a piece of code outside every function."""
        out: list[list[str]] = []
        failed: list[tuple[list[str], str]] = []
        for reading in readings:
            tokens = tokenize(reading.text)
            try:
                out += _statements(tokens)
            except Unfollowed as why:
                failed.append((tokens, str(why)))
            else:
                readings.follow(reading)
        if readings.missing and failed:
            self._lose(failed[0][0], file.path, failed[0][1])
        return out

    def _lose(self, tokens: list[str], at: str, why: object) -> None:
        self.lost.append((frozenset(t for t in tokens if t.isidentifier()), f"{at}: {why}"))

    # Types and names.

    def _read_types(self) -> None:
        """Read every typedef and struct. A pass that learns a name may let the next one read more."""
        pending = [tokens for file in self.sources.files for tokens in file.statements if _names_type(tokens)]
        every = pending
        while pending:
            left = [tokens for tokens in pending if not self._read_type(tokens)]
            if len(left) == len(pending):
                break
            pending = left
        self.world.types.forget()
        for tokens in every:
            self._read_type(tokens)

    def _read_type(self, tokens: list[str]) -> bool:
        reader = TypeReader(self.world.types)
        cursor = Cursor(tokens)
        alias = cursor.accept(_TYPEDEF)
        named = [t for t in tokens if t.isidentifier()]
        try:
            base = reader.specifier(cursor, named[-1] if alias and named else "")
            if alias:
                for one in reader.declarators(cursor, base):
                    self.world.types.define(one.name, one.type)
        except Unfollowed:
            return False
        return True

    def _declare_functions(self, file: File) -> None:
        """Give each function with a body its signature, before a prototype can give it another."""
        reader = TypeReader(self.world.types)
        for one in file.bodies:
            text = next(iter(self.sources.readings(file, f"{one.header_text} {one.name}({one.params})"))).text
            private = one.static and not file.header
            key = f"{file.path}:{one.name}" if private else one.name
            try:
                cursor = Cursor(tokenize(text))
                kind = reader.declarator(cursor, reader.specifier(cursor)).type
            except Unfollowed:
                kind = CType(FUNCTION, (), CType(UNKNOWN))
            signature = Signature(key, kind)
            self.world.bodies.add(key)
            self.world.signatures[key] = signature
            (self._names[file.path].functions if private else self.world.functions)[one.name] = signature

    def _declare(self, file: File) -> None:
        """Keep the type of each global and prototype."""
        reader = TypeReader(self.world.types)
        for tokens in file.statements:
            if tokens[0] in (_TYPEDEF, "asm", "__asm__"):
                continue
            private = "static" in tokens and not file.header
            try:
                self._declare_one(file, reader, tokens, private)
            except Unfollowed as why:
                self._lose(tokens, file.path, why)

    def _declare_one(self, file: File, reader: TypeReader, tokens: list[str], private: bool) -> None:
        cursor = Cursor(tokens)
        base = reader.specifier(cursor)
        while cursor.peek():
            one = reader.declarator(cursor, base)
            if one.type.base == FUNCTION and not one.type.steps:
                self.world.functions.setdefault(one.name, Signature(one.name, one.type))
            elif private:
                node = self.graph.typed(self.graph.node(GLOBAL, one.name, file.path), one.type)
                self._names[file.path].private[one.name] = (node, one.type)
            else:
                found = (self.world.shared(one.name, one.type), one.type)
                known = self._declared.setdefault(one.name, {}).setdefault(file.path, [])
                if found[0] not in [node for node, _ in known]:
                    known.append(found)
            self.world.declare(one)
            if cursor.accept("="):
                cursor.until(frozenset({","}))
            if cursor.peek():
                cursor.expect(",")

    # Code.

    def _read_file(self, file: File) -> None:
        for tokens in file.statements:
            if "=" in tokens and tokens[0] != _TYPEDEF:
                self._read_values(file, tokens)
        for one in file.bodies:
            self._read_body(file, one)

    def _reader(self, file: File, name: str, at: str) -> Statements:
        names = self._names[file.path]
        reader = Statements(self.world, Scope(name, at, names.functions, names, file.path))
        self.world.types.typeof = lambda tokens: reader.comma(Cursor(tokens)).type
        return reader

    def _read_values(self, file: File, tokens: list[str]) -> None:
        """The values a file gives its globals."""
        reader = self._reader(file, file.path, file.path)
        cursor = Cursor(tokens)
        try:
            base = reader.reader.specifier(cursor)
            while cursor.peek():
                one = reader.reader.declarator(cursor, base)
                if cursor.accept("="):
                    known = self._names[file.path].private.get(one.name)
                    node = known[0] if known else self.world.shared(one.name, one.type)
                    reader.initialize(cursor, one.type, node)
                if cursor.peek():
                    cursor.expect(",")
        except (Unfollowed, ValueError) as why:
            self._lose(tokens, file.path, why)

    def _read_body(self, file: File, one: Definition) -> None:
        signature = self._names[file.path].functions.get(one.name) or self.world.functions[one.name]
        at = file.at(one.start)
        readings = self.sources.readings(file, file.code[one.start : one.end])
        failed: list[tuple[list[str], str]] = []
        for turn, reading in enumerate(readings):
            tokens = tokenize(reading.text)
            why = self._try_body(self._reader(file, f"{file.path}:{one.name}:{turn}", at), tokens, signature)
            if why:
                failed.append((tokens, why))
            else:
                readings.follow(reading)
                self.world.texts.setdefault(signature.key, []).append(tokens)
                self._homes.setdefault(signature.key, set()).add(file.path)
        if readings.missing and failed:
            self._lose(failed[0][0], at, failed[0][1])
            self._outside(signature, f"{at} cannot be followed")

    def _try_body(self, reader: Statements, tokens: list[str], signature: Signature) -> str:
        """Read one version of a body, with each type its globals may have until one fits. Gives why none does."""
        names = self._names[reader.scope.path]
        names.turn, names.turns = 0, 1
        first = ""
        while names.turn < names.turns:
            try:
                self._read_version(reader, tokens, signature)
            except (Unfollowed, ValueError, RecursionError) as why:
                first = first or str(why)
                names.turn += 1
                reader.scope.locals.clear()
            else:
                first = ""
                break
        names.turn = 0
        return first

    def _read_version(self, reader: Statements, tokens: list[str], signature: Signature) -> None:
        cursor = Cursor(tokens)
        declared = reader.reader.declarator(cursor, reader.reader.specifier(cursor))
        result = declared.type.result or NOTHING
        for place, name in enumerate(declared.params):
            kind = declared.type.params[place]
            node = self.graph.typed(self.graph.node(PARAMETER, signature.key, str(place)), kind)
            reader.scope.locals[name] = (node, kind)
        returns = self.graph.typed(self.graph.node(RETURN, signature.key), result)
        reader.body(cursor.group(), returns, result)
        if cursor.peek():
            raise Unfollowed(f"{cursor.peek()} stands after the body")

    def _outside(self, signature: Signature, why: str) -> None:
        for place in range(len(signature.type.params)):
            self.graph.leaves(self.graph.node(PARAMETER, signature.key, str(place)), why)
        self.graph.leaves(self.graph.node(RETURN, signature.key), why)

    def _read_assembly(self, files: list[tuple[str, str]]) -> None:
        """A global that an assembly source names is used there in a way this cannot read.

        Assembly knows no field by its name. It reaches a struct through such a global or through an argument, and an
        argument of a function with no C source leaves the C anyway.
        """
        for path, text in files:
            for name in _WORD.findall(text):
                self._assembly.setdefault(name, f"{path} is assembly")

    # What only the whole tree can say.

    def _dead(self, sources: list[str], assembly: list[str], entry: Callable[[str], str]) -> frozenset[str]:
        """The functions with no call, no address taken, no other mention and no other way in."""
        mentions = Mentions(sources, assembly, [words for words, _ in self.lost])
        unused = self.world.bodies - self.world.direct - self.world.taken
        named = {key: key.rsplit(":", 1)[-1] for key in unused}
        return frozenset(key for key, name in named.items() if not mentions.names(name) and not entry(name))

    def _close(self) -> None:
        values = [(f.path, s) for f in self.sources.files for s in f.statements if "=" in s and s[0] != _TYPEDEF]
        lost = frozenset(self._assembly).union(*(words for words, _ in self.lost))
        self.pools, self.shared = split_objects(Tree(self.world, self._names, self._homes, values, lost))
        self._link_unions()
        self._mark_outside()
        self.graph.settle()
        Calls(self.world).link(self.dead)
        self.graph.settle()

    def _link_unions(self) -> None:
        """The fields of a union share their bytes."""
        records = self.world.types.records
        for record in records.values():
            if not record.union:
                continue
            nodes = [n for owner, name in self._leaves(record.fields) if (n := self.graph.find(FIELD, owner, name))]
            for other in nodes[1:]:
                self.graph.same(nodes[0], other)

    def _leaves(self, fields: Mapping[str, tuple[str, CType]]) -> Iterator[tuple[str, str]]:
        """The fields in these fields, down through each struct held by value."""
        for name, (owner, kind) in fields.items():
            inner = self.world.types.records.get(kind.base)
            if inner is not None and "*" not in kind.steps:
                yield from self._leaves(inner.fields)
            else:
                yield owner, name

    def _mark_outside(self) -> None:
        """Mark each place that code can use which this could not read."""
        words = {name: at for names, at in reversed(self.lost) for name in names}
        shared = self._assembly | words
        for node, key in enumerate(list(self.graph.keys)):
            if key[0] == PARAMETER:
                self._mark_parameter(node, key[1], int(key[2]))
            elif key[0] in (GLOBAL, FIELD):
                why = shared.get(key[1]) if key[0] == GLOBAL else words.get(key[2])
                if why:
                    self.graph.leaves(node, why)
                    self.graph.leaves(self.graph.address(node), why)

    def _mark_parameter(self, node: int, key: str, place: int) -> None:
        signature = self.world.signature(key)
        if key not in self.world.bodies:
            self.graph.leaves(node, f"{key} has no C source here")
        elif signature is not None and place >= len(signature.type.params):
            self.graph.leaves(node, f"{key} takes more than it declares")


def _names_type(tokens: list[str]) -> bool:
    return tokens[0] == _TYPEDEF or any(t in ("struct", "union", "enum") for t in tokens)


def _statements(tokens: list[str]) -> list[list[str]]:
    """The declarations of code outside every function."""
    out: list[list[str]] = []
    cursor = Cursor(tokens)
    while cursor.peek():
        if cursor.peek() in (";", "}", ")", "]"):
            cursor.take()
        else:
            out.append(cursor.until(_END))
    return out
