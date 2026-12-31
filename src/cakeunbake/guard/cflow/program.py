"""Reads a whole tree of C code into one graph of its pointers."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

from cakeunbake.guard.cflow.graph import FIELD, GLOBAL, PARAMETER, RETURN
from cakeunbake.guard.cflow.statements import Statements
from cakeunbake.guard.cflow.tokens import Cursor, Unfollowed, tokenize, variants
from cakeunbake.guard.cflow.types import FUNCTION, NOTHING, UNKNOWN, VOID, CType, TypeReader, TypeTable
from cakeunbake.guard.cflow.world import Scope, Signature, World
from cakeunbake.guard.fields import DIRECTIVE
from cakeunbake.guard.shadow import Define, expand
from cakeunbake.guard.source import Definition, definitions, line_of
from cakeunbake.language import is_header

_DEFINE = re.compile(r"[ \t]*#[ \t]*define[ \t]+(?P<name>\w+)(?P<params>\([^)]*\))?(?P<body>.*)", re.S)
_WORD = re.compile(r"[A-Za-z_]\w*")
_LINKAGE = re.compile(r'\bextern\s*"[^"]*"\s*\{?')
_END = frozenset({";"})
_TYPEDEF = "typedef"
_NO_NAMES: Mapping[str, tuple[int, CType]] = {}


@dataclass
class _File:
    """One file of the tree, with its own names and what of it is still to be read."""

    path: str
    code: str
    header: bool
    macros: dict[str, list[Define]] = field(default_factory=dict)
    functions: dict[str, Signature] = field(default_factory=dict)
    variables: dict[str, tuple[int, CType]] = field(default_factory=dict)
    bodies: list[Definition] = field(default_factory=list)
    statements: list[tuple[list[str], str]] = field(default_factory=list)

    def at(self, offset: int) -> str:
        return f"{self.path}:{line_of(self.code, offset)}"


class Program:
    """The pointers of a tree. `files` is each C file with its stripped code, `assembly` each other source."""

    def __init__(self, files: list[tuple[str, str]], assembly: list[tuple[str, str]]) -> None:
        self.world = World(TypeTable())
        self.graph = self.world.graph
        self.lost: list[tuple[frozenset[str], str]] = []
        """The words of each piece of code that could not be followed, and where it stands."""
        self._macros: dict[str, list[Define]] = {}
        self._files = [_File(path, code, is_header(path)) for path, code in files]
        for one in self._files:
            self._read_macros(one)
        for one in self._files:
            self._split(one)
        self._read_types()
        for one in self._files:
            self._declare_functions(one)
        for one in self._files:
            self._declare(one)
        for one in self._files:
            self._read_file(one)
        self._read_assembly(assembly)
        self._close()

    # Text.

    def _read_macros(self, file: _File) -> None:
        for directive in DIRECTIVE.finditer(file.code):
            found = _DEFINE.fullmatch(directive.group(0))
            if not found:
                continue
            params = found.group("params")
            names = None if params is None else tuple(p.strip() for p in params[1:-1].split(","))
            one = Define(names, found.group("body").strip())
            for table in (file.macros, self._macros):
                known = table.setdefault(found.group("name"), [])
                if one not in known:
                    known.append(one)

    def _texts(self, file: _File, code: str) -> Iterator[str]:
        """The code with its macros expanded, once for each branch and for each meaning of a macro."""
        branches = list(variants(code))
        meanings = self._meanings(file, set(_WORD.findall(code)))
        turns = max([len(branches), *(len(known) for known in meanings.values())])
        for turn in range(turns):
            text = branches[turn % len(branches)]
            yield expand(text, {n: known[turn % len(known)] for n, known in meanings.items()}) if meanings else text

    def _meanings(self, file: _File, words: set[str]) -> dict[str, list[Define]]:
        """Every macro these words use, through other macros too."""
        out: dict[str, list[Define]] = {}
        pending = words
        while pending:
            found = {w: file.macros.get(w) or self._macros[w] for w in pending if w in self._macros and w not in out}
            out |= found
            pending = {w for known in found.values() for one in known for w in _WORD.findall(one.body)}
        return out

    def _split(self, file: _File) -> None:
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
            written = {" ".join(s) for text in variants(_LINKAGE.sub(" ", part)) for s in self._statements(file, text)}
            file.statements += [(s, file.path) for one in sorted(written) for s in self._expanded(file, one)]

    def _expanded(self, file: _File, statement: str) -> list[list[str]]:
        """One statement with its macros expanded, once for each meaning they have."""
        if self._macros.keys().isdisjoint(_WORD.findall(statement)):
            return [tokenize(statement)]
        return [s for text in self._texts(file, statement) for s in self._statements(file, text)]

    def _statements(self, file: _File, text: str) -> list[list[str]]:
        """The declarations of code outside every function."""
        out: list[list[str]] = []
        cursor = Cursor(tokenize(text))
        while cursor.peek():
            if cursor.peek() in (";", "}", ")", "]"):
                cursor.take()
                continue
            try:
                out.append(cursor.until(_END))
            except Unfollowed:
                self._lose(cursor.tokens[cursor.at :], file.path, "the brackets do not close")
                break
        return out

    def _lose(self, tokens: list[str], at: str, why: object) -> None:
        self.lost.append((frozenset(t for t in tokens if t.isidentifier()), f"{at}: {why}"))

    # Types and names.

    def _read_types(self) -> None:
        """Read every typedef and struct. A pass that learns a name may let the next one read more."""
        pending = [tokens for file in self._files for tokens, _ in file.statements if _names_type(tokens)]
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

    def _declare_functions(self, file: _File) -> None:
        """Give each function with a body its signature, before a prototype can give it another."""
        reader = TypeReader(self.world.types)
        for one in file.bodies:
            text = next(self._texts(file, f"{one.header_text} {one.name}({one.params})"))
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
            (file.functions if private else self.world.functions)[one.name] = signature

    def _declare(self, file: _File) -> None:
        """Keep the type of each global and prototype."""
        reader = TypeReader(self.world.types)
        for tokens, at in file.statements:
            if tokens[0] in (_TYPEDEF, "asm", "__asm__"):
                continue
            private = "static" in tokens and not file.header
            try:
                self._declare_one(file, reader, tokens, private)
            except Unfollowed as why:
                self._lose(tokens, at, why)

    def _declare_one(self, file: _File, reader: TypeReader, tokens: list[str], private: bool) -> None:
        cursor = Cursor(tokens)
        base = reader.specifier(cursor)
        while cursor.peek():
            one = reader.declarator(cursor, base)
            if one.type.base == FUNCTION and not one.type.steps:
                self.world.functions.setdefault(one.name, Signature(one.name, one.type))
            elif private:
                node = self.graph.typed(self.graph.node(GLOBAL, one.name, file.path), one.type)
                file.variables[one.name] = (node, one.type)
            else:
                self.world.variables.setdefault(one.name, one.type)
            if cursor.accept("="):
                cursor.until(frozenset({","}))
            if cursor.peek():
                cursor.expect(",")

    # Code.

    def _read_file(self, file: _File) -> None:
        for tokens, at in file.statements:
            if "=" in tokens and tokens[0] != _TYPEDEF:
                self._read_values(file, tokens, at)
        for one in file.bodies:
            self._read_body(file, one)

    def _reader(self, file: _File, name: str, at: str) -> Statements:
        reader = Statements(self.world, Scope(name, at, file.functions, file.variables))
        self.world.types.typeof = lambda tokens: reader.comma(Cursor(tokens)).type
        return reader

    def _read_values(self, file: _File, tokens: list[str], at: str) -> None:
        """The values a file gives its globals."""
        reader = self._reader(file, file.path, at)
        cursor = Cursor(tokens)
        try:
            base = reader.reader.specifier(cursor)
            while cursor.peek():
                one = reader.reader.declarator(cursor, base)
                if cursor.accept("="):
                    known = file.variables.get(one.name)
                    node = known[0] if known else self.graph.typed(self.graph.node(GLOBAL, one.name), one.type)
                    reader.initialize(cursor, one.type, node)
                if cursor.peek():
                    cursor.expect(",")
        except (Unfollowed, ValueError) as why:
            self._lose(tokens, at, why)

    def _read_body(self, file: _File, one: Definition) -> None:
        private = file.functions.get(one.name)
        signature = private or self.world.functions[one.name]
        at = file.at(one.start)
        text = file.code[one.start : one.end]
        for turn, version in enumerate(self._texts(file, text)):
            reader = self._reader(file, f"{file.path}:{one.name}:{turn}", at)
            tokens = tokenize(version)
            try:
                self._read_version(reader, tokens, signature)
            except (Unfollowed, ValueError, RecursionError) as why:
                self._lose(tokens, at, why)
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
        for number in range(len(world.indirect)):
            self._link_loose(number, loose)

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
