"""Reads a whole tree of C code into one graph of its pointers."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from cakeunbake.guard.cflow.graph import FIELD, GLOBAL, PARAMETER, RETURN
from cakeunbake.guard.cflow.sources import File, Readings, Sources
from cakeunbake.guard.cflow.statements import Statements
from cakeunbake.guard.cflow.tokens import Cursor, Unfollowed, tokenize
from cakeunbake.guard.cflow.types import FUNCTION, NOTHING, UNKNOWN, VOID, CType, TypeReader, TypeTable
from cakeunbake.guard.cflow.world import Scope, Signature, World
from cakeunbake.guard.source import Definition, definitions

_WORD = re.compile(r"[A-Za-z_]\w*")
_LINKAGE = re.compile(r'\bextern\s*"[^"]*"\s*\{?')
_END = frozenset({";"})
_TYPEDEF = "typedef"


@dataclass
class _Names:
    """The globals and functions that one file sees: its own `static` ones, then those its includes declare."""

    path: str
    sources: Sources
    declared: Mapping[str, Mapping[str, tuple[int, CType]]]
    functions: dict[str, Signature] = field(default_factory=dict)
    private: dict[str, tuple[int, CType]] = field(default_factory=dict)

    def get(self, name: str) -> tuple[int, CType] | None:
        """The node and type of a global. Which type it has here must be certain."""
        among = self.declared.get(name)
        if name in self.private or among is None:
            return self.private.get(name)
        nodes = dict(among.values())
        if len(nodes) == 1:
            return next(iter(nodes.items()))
        found = self.sources.nearest(self.path, {path: node for path, (node, _) in among.items()})
        if found is None:
            raise Unfollowed(f"{name} has {len(nodes)} types and no include says which")
        return found, nodes[found]


class Program:
    """The pointers of a tree. `files` is each C file with its text and stripped code, `assembly` each other source."""

    def __init__(
        self,
        files: list[tuple[str, str, str]],
        assembly: list[tuple[str, str]],
        include: Sequence[str] = (),
        allocators: frozenset[str] = frozenset(),
    ) -> None:
        self.world = World(TypeTable(), allocators=allocators)
        self.graph = self.world.graph
        self.lost: list[tuple[frozenset[str], str]] = []
        """The words of each piece of code that could not be followed, and where it stands."""
        self.sources = Sources(files, include)
        self._declared: dict[str, dict[str, tuple[int, CType]]] = {}
        self._names = {file.path: _Names(file.path, self.sources, self._declared) for file in self.sources.files}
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
        self._close()

    # Text.

    def _split(self, file: File) -> None:
        """Set the function bodies of a file apart from its declarations."""
        code = file.code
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
                self._declared.setdefault(one.name, {}).setdefault(file.path, found)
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
        reader = Statements(self.world, Scope(name, at, names.functions, names))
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
            try:
                self._read_version(self._reader(file, f"{file.path}:{one.name}:{turn}", at), tokens, signature)
            except (Unfollowed, ValueError, RecursionError) as why:
                failed.append((tokens, str(why)))
            else:
                readings.follow(reading)
        if readings.missing and failed:
            self._lose(failed[0][0], at, failed[0][1])
            self._outside(signature, f"{at} cannot be followed")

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
        """A name in an assembly source is used there in a way this cannot read."""
        for path, text in files:
            self.lost.append((frozenset(_WORD.findall(text)), f"{path} is assembly"))

    # What only the whole tree can say.

    def _close(self) -> None:
        self._link_unions()
        self._mark_outside()
        self.graph.settle()
        self._link_calls()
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
        for node, key in enumerate(list(self.graph.keys)):
            if key[0] == PARAMETER:
                self._mark_parameter(node, key[1], int(key[2]))
            elif key[0] in (GLOBAL, FIELD):
                name = key[1] if key[0] == GLOBAL else key[2]
                if name in words:
                    self.graph.leaves(node, words[name])
                    self.graph.leaves(self.graph.address(node), words[name])

    def _mark_parameter(self, node: int, key: str, place: int) -> None:
        signature = self.world.signature(key)
        if key not in self.world.bodies:
            self.graph.leaves(node, f"{key} has no C source here")
        elif signature is not None and place >= len(signature.type.params):
            self.graph.leaves(node, f"{key} takes more than it declares")

    def _link_calls(self) -> None:
        """Join each call through a pointer to the functions the pointer may hold."""
        world, graph = self.world, self.graph
        linked: set[tuple[int, str]] = set()
        calls: dict[int, list[int]] = {}
        for number, call in enumerate(world.indirect):
            for node in call.callee:
                calls.setdefault(node, []).append(number)
        grew = True
        while grew:
            found = {
                (number, key)
                for key in world.taken
                for node in graph.reach([graph.node("function", key)]) & calls.keys()
                for number in calls[node]
            }
            grew = not found <= linked
            for number, key in sorted(found - linked):
                self._link(number, key)
            linked |= found
        reached_names = {key for _, key in linked}
        loose = sorted(world.bodies - world.direct - reached_names)
        for number, call in enumerate(world.indirect):
            if not self._is_certain(call.callee):
                self._link_loose(number, loose)

    def _is_certain(self, callee: tuple[int, ...]) -> bool:
        """True when everything a pointer may hold is a function named in the tree."""
        graph = self.graph
        roots = [n for n in graph.sources(callee) if not graph.back[n] or n in graph.outside]
        return bool(roots) and all(graph.keys[n][0] == "function" for n in roots)

    def _link(self, number: int, key: str) -> None:
        call = self.world.indirect[number]
        for place, value in enumerate(call.arguments):
            target = self.graph.node(PARAMETER, key, str(place))
            for node in value.nodes:
                self.graph.flow(node, target)
        self.graph.flow(self.graph.node(RETURN, key), call.result)

    def _link_loose(self, number: int, loose: list[str]) -> None:
        """A function that nothing in the tree calls may be what any pointer of its kind holds."""
        call = self.world.indirect[number]
        for place, value in enumerate(call.arguments):
            if value.nodes:
                shared = self._any_callee(len(call.arguments), place, loose)
                for node in value.nodes:
                    self.graph.flow(node, shared)

    def _any_callee(self, arity: int, place: int, loose: list[str]) -> int:
        """The place of one argument of every call through a pointer with this many arguments."""
        shared = self.graph.node("indirect", str(arity), str(place))
        if self.graph.types[shared] is None:
            self.graph.typed(shared, CType(VOID, ("*",)))
            for key in loose:
                target = self.graph.find(PARAMETER, key, str(place))
                if target is not None and self._arity(key) == arity:
                    self.graph.flow(shared, target)
        return shared

    def _arity(self, key: str) -> int:
        signature = self.world.signature(key)
        return len(signature.type.params) if signature else -1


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
