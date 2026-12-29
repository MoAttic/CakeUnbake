"""Assembler macros that stand outside a function body and change the instructions of the functions after them.

`__asm__(".macro sw reg,slot\\n ... .endm")` at file scope makes the assembler rewrite each `sw` that the compiler
emits from there on. The body of the function below reads as plain C, but its bytes come from the macro. This module
finds the functions that assemble while such a macro is in force:

- A macro that purges itself, or that a condition ends, reaches the next function.
- A macro that nothing ends reaches every function up to a file scope `.purgem` of its name, or the end of the file.

Only a macro named for an instruction counts, since the compiler never emits any other name. A `glabel` is none.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from cakeunbake.binary.mips import MNEMONICS
from cakeunbake.guard.fields import DIRECTIVE, blank
from cakeunbake.guard.source import definitions, depths, strip

ASM_WORDS = frozenset({"__asm__", "__asm", "asm"})
_TOKEN = re.compile(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[A-Za-z_]\w*|\\\n|##|.', re.S)
_NAME = re.compile(r"[A-Za-z_]\w*")
_ESCAPE = re.compile(r"\\(.)", re.S)
_INLINE = re.compile(r"\b(?:__)?inline(?:__)?\b")
_MACRO = re.compile(r"\.macro\s+([^\s,]+)")
_PURGE = re.compile(r"\.purgem\s+([^\s,]+)")
_CONDITION = re.compile(r"\.(?:if\w*|exitm)\b")


@dataclass(frozen=True)
class Define:
    """What the preprocessor needs of one `#define`: its parameters, or None for a plain name, and its raw body."""

    params: tuple[str, ...] | None
    body: str


@dataclass(frozen=True)
class _Statement:
    """What one file scope assembler statement does: whether it puts a macro over an instruction, whether nothing
    ends that macro, the names a later `.purgem` ends it by, and the names the statement purges itself.
    """

    at: int
    shadows: bool
    stands: bool
    held: frozenset[str]
    purges: frozenset[str]


def _arguments(tokens: Sequence[str], at: int) -> tuple[list[str], int] | None:
    """The arguments of a macro call whose name ends before `at` and the index after it, or None for no call."""
    while at < len(tokens) and tokens[at].isspace():
        at += 1
    if at >= len(tokens) or tokens[at] != "(":
        return None
    args, level = [""], 0
    for i in range(at, len(tokens)):
        token = tokens[i]
        level += (token == "(") - (token == ")")
        if level == 0:
            return [a.strip() for a in args], i + 1
        if token == "," and level == 1:
            args.append("")
        elif i > at:
            args[-1] += token
    return None


def _substitute(define: Define, args: Sequence[str], expanded: Sequence[str]) -> str:
    """The body of a macro with its arguments in place: `#x` as a string, `x` expanded and `a##b` joined."""
    params = define.params or ()
    raw, full = dict(zip(params, args, strict=False)), dict(zip(params, expanded, strict=False))
    if params and params[-1] == "__VA_ARGS__":
        raw["__VA_ARGS__"] = ", ".join(args[len(params) - 1 :])
        full["__VA_ARGS__"] = ", ".join(expanded[len(params) - 1 :])
    tokens = [t for t in _TOKEN.findall(define.body) if t != "\\\n"]
    out: list[str] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token == "#":
            name = next((k for k in range(i + 1, len(tokens)) if not tokens[k].isspace()), i)
            if tokens[name] in raw:
                text = " ".join(raw[tokens[name]].split())
                out.append('"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"')
                i = name + 1
                continue
        if token == "##":
            while out and out[-1].isspace():
                out.pop()
            while i + 1 < len(tokens) and tokens[i + 1].isspace():
                i += 1
        else:
            out.append(full.get(token, token))
        i += 1
    return "".join(out)


def expand(text: str, known: Mapping[str, Define], hidden: frozenset[str] = frozenset()) -> str:
    """C text with every known macro expanded. A macro is not expanded again inside itself."""
    tokens = _TOKEN.findall(text)
    out: list[str] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        define = known.get(token) if token not in hidden else None
        if define is None:
            out.append(token)
        elif define.params is None:
            out.append(expand(_substitute(define, (), ()), known, hidden | {token}))
        elif call := _arguments(tokens, i):
            args, i = call
            body = _substitute(define, args, [expand(a, known, hidden) for a in args])
            out.append(expand(body, known, hidden | {token}))
        else:
            out.append(token)
    return "".join(out)


def _assembly(expanded: str) -> str:
    """The text the assembler reads: the string literals after the first assembler keyword, joined and unescaped."""
    tokens = _TOKEN.findall(expanded)
    first = next((i for i, t in enumerate(tokens) if t in ASM_WORDS), len(tokens))
    joined = "".join(t[1:-1] for t in tokens[first:] if t.startswith('"') and len(t) > 1)
    return _ESCAPE.sub(lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), joined)


def _read(at: int, assembly: str) -> _Statement:
    """What the assembler does with the text of one statement."""
    names: list[str] = []
    purges: set[str] = set()
    outer: list[tuple[str, list[str]]] = []
    level = 0
    for line in (part.strip() for part in re.split(r"[\n;]", assembly)):
        if level:
            outer[-1][1].append(line)
        if found := _MACRO.match(line):
            names.append(found.group(1))
            if not level:
                outer.append((found.group(1), []))
            level += 1
        elif line.startswith(".endm"):
            level = max(0, level - 1)
        elif not level and (found := _PURGE.match(line)):
            purges.add(found.group(1))
    held: set[str] = set()
    stands = False
    for name, body in outer:
        if any((found := _PURGE.match(line)) and found.group(1) == name for line in body):
            continue
        held.add(name)
        again = any(line.split()[:1] == [name] for line in body)
        stands |= name in MNEMONICS or (again and not any(_CONDITION.match(line) for line in body))
    # `\op` is a macro whose name is an argument of the macro around it.
    shadows = any(name in MNEMONICS or name.startswith("\\") for name in names)
    return _Statement(at, shadows, stands, frozenset(held), frozenset(purges))


_CALL = re.compile(r"\s*(?:(?:volatile|__volatile__)\s*)?\(")


def _call_end(code: str, at: int) -> int:
    """The offset after the call whose name ends at `at` in stripped code, or `at` when no call follows."""
    opened = _CALL.match(code, at)
    if not opened:
        return at
    level = 0
    for i in range(opened.end() - 1, len(code)):
        level += (code[i] == "(") - (code[i] == ")")
        if level == 0:
            return i + 1
    return len(code)


def _statements(text: str, own: Sequence[tuple[int, str, Define]], known: dict[str, Define]) -> list[_Statement]:
    """The file scope assembler statements of a file, written out or through a macro. `own` is the macros of the file
    by the offset after each, and `known` those in force before it. It takes in `own` as the text goes on.
    """
    code = strip(text)
    depth = depths(code)
    pending = list(own)
    plain = DIRECTIVE.sub(blank, code)
    out: list[_Statement] = []
    done = 0
    for word in _NAME.finditer(plain):
        if word.start() < done or depth[word.start()]:
            continue
        while pending and pending[0][0] <= word.start():
            _, name, define = pending.pop(0)
            known[name] = define
        if word.group(0) not in ASM_WORDS and word.group(0) not in known:
            continue
        done = _call_end(plain, word.end())
        assembly = _assembly(expand(text[word.start() : done], known))
        if ".macro" in assembly or ".purgem" in assembly:
            out.append(_read(word.start(), assembly))
    for _, name, define in pending:
        known[name] = define
    return out


@dataclass(frozen=True)
class Source:
    """One file as this module reads it: its text and its macros, each with the offset after its `#define`."""

    text: str
    defines: tuple[tuple[int, str, Define], ...]


def shadowed(source: Source, included: Sequence[tuple[int, Source]]) -> list[str]:
    """The functions of a file that assemble while a macro from outside a body stands over an instruction.

    `included` is each header the file reaches, in reading order, with the offset of the `#include` that brings it in.
    """
    if not any(".macro" in s.text for s in (source, *(s for _, s in included))):
        return []
    known: dict[str, Define] = {}
    statements: list[_Statement] = []
    for at, header in included:
        statements += [
            _Statement(at, s.shadows, s.stands, s.held, s.purges)
            for s in _statements(header.text, header.defines, known)
        ]
    statements += _statements(source.text, source.defines, known)
    statements.sort(key=lambda s: s.at)
    bodies = [d for d in definitions(strip(source.text)) if d.body]
    out: list[str] = []
    for i, statement in enumerate(statements):
        if not statement.shadows:
            continue
        end = next((s.at for s in statements[i + 1 :] if s.purges & statement.held), None)
        for d in bodies:
            if d.start < statement.at:
                continue
            if end is not None and d.start >= end:
                break
            if d.name not in out:
                out.append(d.name)
            # The compiler emits no code where an inline helper is defined, so the macro waits for the next function.
            if end is None and not statement.stands and not _INLINE.search(d.header_text):
                break
    return out
