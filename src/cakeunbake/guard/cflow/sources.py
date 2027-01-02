"""The files of a tree as the compiler sees them: each with the names that its own includes give it."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from cakeunbake.guard.cflow.conditions import Chosen, Cut, Path, builds, covered, cut, forced
from cakeunbake.guard.fields import DIRECTIVE, struct_defs
from cakeunbake.guard.shadow import Define, expand
from cakeunbake.guard.source import Definition, line_of
from cakeunbake.language import is_header

WAY = "__way"
"""What stands between a type name and the number that tells its definitions apart."""
_DEFINE = re.compile(r"[ \t]*#[ \t]*define[ \t]+(?P<name>\w+)(?P<params>\([^)]*\))?(?P<body>.*)", re.S)
_INCLUDE = re.compile(r"^[ \t]*#[ \t]*include[ \t]*[\"<]([^\">\n]+)[\">]", re.M)
_ALIAS = re.compile(r"\btypedef\b(?P<of>[^;{}()]*?)\b(?P<name>[A-Za-z_]\w*)\s*(?:\[[^\]]*\]\s*)*;")
_WORD = re.compile(r"[A-Za-z_]\w*")
_TAGGED = re.compile(r"\b(?:struct|union|enum)\s+\Z")
_DECLARES = re.compile(
    r"(?:\*|\b(?!(?:const|volatile|register|return|else|case|sizeof)\b)[A-Za-z_]\w*(?:\s|\s*\())\s*\Z"
)
"""What stands before the last name in a bracket when that is a value: a star, a type or a function and its bracket."""
_TAG = re.compile(r"(?:struct|union)\s+(\w+)")
_LOOK = 40
"""How far back the word before a name is looked for."""


@dataclass(frozen=True)
class Meaning:
    """One `#define`, and the branches of its file that it stands in."""

    define: Define
    cut: Cut = field(repr=False, compare=False)
    path: Path = ()

    def stands(self, build: frozenset[str]) -> bool:
        """True when a build that defines these names reads it."""
        return all(self.cut.branch(group, build) == branch for group, branch in self.path)

    def names(self) -> set[str]:
        """The names that its conditions ask for."""
        return {n for group, _ in self.path for one in self.cut.groups[group] for n in _WORD.findall(one)}


@dataclass(eq=False)
class File:
    """One file: its code with every type name made single, and what stands outside and inside its functions."""

    path: str
    code: str
    header: bool
    bodies: list[Definition] = field(default_factory=list)
    statements: list[list[str]] = field(default_factory=list)

    def at(self, offset: int) -> str:
        """The place of an offset, for a message."""
        return f"{self.path}:{line_of(self.code, offset)}"


@dataclass(frozen=True)
class Reading:
    """The code one way: its text with macros expanded, and the branches and macro meanings it shows."""

    text: str
    shows: frozenset[object]


class Readings:
    """The ways to read one piece of code until each branch and each macro meaning was read once.

    A build never mixes the branches of two versions, so a way that does may be no C at all. The reader says which
    ways it could follow, and only what none of them shows is lost.
    """

    def __init__(self, code: str, meanings: Mapping[str, list[Meaning]]) -> None:
        self._cut = cut(code)
        self._meanings = meanings
        self._several = {name: known for name, known in meanings.items() if len(known) > 1}
        self.missing: set[object] = {()} | self._cut.paths
        self.missing |= {(name, n) for name, known in self._several.items() for n in range(len(known))}

    def __iter__(self) -> Iterator[Reading]:
        names = self._cut.names().union(*(one.names() for known in self._several.values() for one in known))
        for build in builds(n for n in names if n != "defined" and not n.endswith("_H")):
            yield from self._read(self._cut.choose(build), {n: _standing(k, build) for n, k in self._several.items()})
        count = len(self._cut.groups)
        for path in sorted(self._cut.paths):
            yield from self._read(forced(path, count), dict.fromkeys(self._several, 0)) if path in self.missing else ()
        for turn in range(max(map(len, self._several.values()), default=0)):
            yield from self._read(forced((), count), {n: turn % len(known) for n, known in self._several.items()})

    def follow(self, reading: Reading) -> None:
        """This way could be followed."""
        self.missing -= reading.shows

    def _read(self, chosen: Chosen, picks: Mapping[str, int | None]) -> Iterator[Reading]:
        shows = {(), *covered(self._cut.paths, chosen), *picks.items()}
        if not shows.isdisjoint(self.missing):
            macros = {
                name: known[place].define
                for name, known in self._meanings.items()
                if (place := picks.get(name, 0)) is not None
            }
            text = self._cut.text(chosen)
            yield Reading(expand(text, macros) if macros else text, frozenset(shows))


def _standing(known: list[Meaning], build: frozenset[str]) -> int | None:
    return next((n for n, one in enumerate(known) if one.stands(build)), None)


class Sources:
    """Every C file of a tree, each with its text and its stripped code.

    Stripped code holds no strings, so the includes are read from the text. `include` is the folders to look for them.
    """

    def __init__(self, files: list[tuple[str, str, str]], include: Sequence[str]) -> None:
        texts = {path: code for path, _, code in files}
        self._include = include
        self._seen: dict[str, list[str]] = {}
        self._direct = {path: self._included(path, text, texts) for path, text, _ in files}
        self._users: dict[str, list[str]] = {}
        for path in texts:
            for one in self._sees(path) if not is_header(path) else ():
                self._users.setdefault(one, []).append(path)
        names = _shared(texts)
        self._aliases = {name for code in texts.values() for name in _aliased(code)}
        self.files = [File(path, self._renamed(path, code, names), is_header(path)) for path, _, code in files]
        self._macros: dict[str, dict[str, list[Meaning]]] = {}
        for file in self.files:
            self._read_macros(file)

    # What a file sees.

    def _included(self, path: str, text: str, texts: Mapping[str, str]) -> list[str]:
        out = []
        for name in _INCLUDE.findall(text):
            bases = [posixpath.dirname(path), *self._include, ""]
            tried = (posixpath.normpath(posixpath.join(base, name)) for base in bases)
            out += [one for one in tried if one in texts][:1]
        return out

    def _sees(self, path: str) -> list[str]:
        """The file and every file it includes, through others too, in the order they are met."""
        if path not in self._seen:
            met = {path}
            order = [path]
            for one in order:
                fresh = [inner for inner in dict.fromkeys(self._direct[one]) if inner not in met]
                met.update(fresh)
                order += fresh
            self._seen[path] = order
        return self._seen[path]

    def nearest(self, path: str, among: Mapping[str, int]) -> int | None:
        """What this file sees of a name that files define. A header may take what each source that reads it sees."""
        own = next((among[p] for p in self._sees(path) if p in among), None)
        if own is not None or not is_header(path):
            return own
        given = {next((among[p] for p in self._sees(user) if p in among), None) for user in self._users.get(path, [])}
        return given.pop() if len(given) == 1 else None

    def _renamed(self, path: str, code: str, names: Mapping[str, Mapping[str, int]]) -> str:
        """The code with the number of its way put to each type name that has several."""
        known: dict[str, str] = {}
        for word in names.keys() & set(_WORD.findall(code)):
            way = self.nearest(path, names[word])
            if way is not None:
                known[word] = f"{word}{WAY}{way}"

        def rename(found: re.Match[str]) -> str:
            word = found.group(0)
            if word not in known:
                return word
            start, end = found.span()
            tagged = _TAGGED.search(code[max(0, start - _LOOK) : start]) is not None
            named = word in self._aliases and _is_type_use(code, start, end)
            return known[word] if tagged or named else word

        return _WORD.sub(rename, code) if known else code

    # Macros.

    def _read_macros(self, file: File) -> None:
        pieces = cut(file.code)
        for directive in DIRECTIVE.finditer(file.code):
            found = _DEFINE.fullmatch(directive.group(0))
            if not found:
                continue
            params = found.group("params")
            names = None if params is None else tuple(p.strip() for p in params[1:-1].split(","))
            one = Meaning(Define(names, found.group("body").strip()), pieces, pieces.around(directive.start()))
            known = self._macros.setdefault(found.group("name"), {}).setdefault(file.path, [])
            if one not in known:
                known.append(one)

    def readings(self, file: File, code: str) -> Readings:
        """The ways to read a piece of the code of a file, with every macro that the file sees there."""
        out: dict[str, list[Meaning]] = {}
        pending = set(_WORD.findall(code))
        while pending:
            fresh = {w: self._meaning(file, w) for w in pending & self._macros.keys() if w not in out}
            out |= fresh
            pending = {w for known in fresh.values() for one in known for w in _WORD.findall(one.define.body)}
        return Readings(code, {name: known for name, known in out.items() if known})

    def _meaning(self, file: File, name: str) -> list[Meaning]:
        among = self._macros[name]
        paths = list(among)
        found = self.nearest(file.path, {path: n for n, path in enumerate(paths)})
        return among[paths[found]] if found is not None else []


def _shared(texts: Mapping[str, str]) -> dict[str, dict[str, int]]:
    """Each type name that files define in different ways: a number for each way, by file."""
    found: dict[str, dict[str, str]] = {}
    for path, code in texts.items():
        for name, body in _defined(code):
            known = found.setdefault(name, {})
            known[path] = known.get(path, "") + body
    out = {}
    for name, bodies in found.items():
        ways = sorted(set(bodies.values()))
        if len(ways) > 1:
            out[name] = {path: ways.index(body) for path, body in bodies.items()}
    return out


def _defined(code: str) -> Iterator[tuple[str, str]]:
    """Each type name that a file defines, with the text that does."""
    for one in struct_defs(code):
        for name in one.names:
            yield name, "".join(code[one.start : one.end].split())
    for alias in _ALIAS.finditer(DIRECTIVE.sub(" ", code)):
        kind, name = alias.groups()
        if name not in _WORD.findall(kind):
            yield name, "".join(alias.group(0).split())


def _aliased(code: str) -> Iterator[str]:
    """Each name that a typedef gives. The tag of a struct alone is no type without the word before it."""
    for one in struct_defs(code):
        yield from one.names[1:] if _TAG.match(code, one.start) else one.names
    for alias in _ALIAS.finditer(DIRECTIVE.sub(" ", code)):
        yield alias.group("name")


def _is_type_use(code: str, start: int, end: int) -> bool:
    """True where a typedef name stands for its type, and not for a field, a variable or a function that shares it."""
    before = code[max(0, start - _LOOK) : start]
    if before.rstrip().endswith((".", "->")):
        return False
    after = code[end : end + _LOOK].lstrip()[:1]
    if before.rstrip().endswith("}") and after in (";", ",", "["):
        return True
    if after == ")" and _DECLARES.search(before):
        return False
    if after.isalpha() or after in ("_", "*", ")"):
        return True
    statement = code[max(code.rfind(mark, 0, start) for mark in ";{}") + 1 : start]
    return after in (";", ",", "[") and "typedef" in statement.split()
