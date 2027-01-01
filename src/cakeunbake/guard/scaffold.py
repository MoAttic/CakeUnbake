"""The definitions of the INCLUDE_ASM scaffolding, which are no cheat.

A function still in assembly is written as `INCLUDE_ASM(dir, name);`, which its own budget counts. The macros that
make those lines work are inline assembly by need. A definition is exempt only in a file named `include_asm.h`,
under one of the scaffolding names, as one `__asm__` statement without operands, and when every line it assembles
is a directive of the list below. An instruction, a second statement or any other directive stays a cheat.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import PurePosixPath

from cakeunbake.guard.fields import DIRECTIVE
from cakeunbake.guard.hardware import without_hand_written
from cakeunbake.guard.source import Hit, line_of, strip

HEADER = "include_asm.h"
_NAMES = frozenset({"INCLUDE_ASM", "INCLUDE_RODATA", "INCLUDE_DATA", "INCLUDE_BSS"})
_STRING = r'"(?:[^"\\\n]|\\.)*"'
_STATEMENT = re.compile(
    r"\s*#\s*define\s+(?P<name>\w+)\((?P<params>[\w, \t]*)\)\s*__asm__\s*\((?P<template>.*)\)\s*", re.S
)
_TEXT_MACRO = re.compile(rf"\s*#\s*define\s+(?P<name>\w+)[ \t]+(?P<template>(?:{_STRING}\s*)+)")
_PIECE = re.compile(rf"\s*(?:(?P<string>{_STRING})|(?P<stringize>#)?\s*(?P<word>[A-Za-z_]\w*))\s*")
_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}
# Parameters stand in the assembled text as private use characters, so that a line can say which one it takes.
_FIRST_PARAMETER = 0xE000
_ARGUMENT = f"[{chr(_FIRST_PARAMETER)}-{chr(_FIRST_PARAMETER + 7)}]"
# The second parameter of each scaffolding macro is the symbol it includes.
_SYMBOL = chr(_FIRST_PARAMETER + 1)
_DIRECTIVES = re.compile(
    rf"\.section \.(?:text|rodata|data|bss)(?:\.{_ARGUMENT})?"
    r"|\.set (?:noat|at|noreorder|reorder)"
    rf'|\.include "[^"\n;]*{_SYMBOL}\.s"'
    rf"|\.space {_ARGUMENT}"
    r"|\.ifndef _MACRO_INC_GUARD|\.purgem (?:glabel|dlabel)|\.endif"
    r"|"
)


def _unescape(string: str) -> str | None:
    """The text of one C string literal, or None when it holds an escape outside `_ESCAPES`."""
    body = string[1:-1]
    if any(escape not in _ESCAPES for escape in re.findall(r"\\(.)", body)):
        return None
    return re.sub(r"\\(.)", lambda found: _ESCAPES[found.group(1)], body)


def _assembled(template: str, params: list[str], texts: dict[str, str]) -> str | None:
    """The text that a template hands to the assembler, or None when a piece of it cannot be read."""
    out = []
    at = 0
    while at < len(template):
        piece = _PIECE.match(template, at)
        if not piece:
            return None
        at = piece.end()
        word = piece.group("word")
        if piece.group("string"):
            text = _unescape(piece.group("string"))
        elif word in params:
            text = chr(_FIRST_PARAMETER + params.index(word))
        else:
            text = None if piece.group("stringize") else texts.get(word)
        if text is None:
            return None
        out.append(text)
    return "".join(out)


def _directives(text: str) -> list[tuple[int, int, str]]:
    """The span and the joined text of each preprocessor directive of a C file."""
    return [
        (found.start(), found.end(), re.sub(r"\\\r?\n", " ", text[found.start() : found.end()]).rstrip())
        for found in DIRECTIVE.finditer(strip(text))
    ]


def _text_macros(directives: list[tuple[int, int, str]]) -> dict[str, str]:
    """The macros of a file that are string literals only and are defined once."""
    found: dict[str, list[str | None]] = {}
    for _, _, directive in directives:
        define = re.match(r"\s*#\s*define\s+(\w+)", directive)
        if define:
            literal = _TEXT_MACRO.fullmatch(directive)
            text = _assembled(literal.group("template"), [], {}) if literal else None
            found.setdefault(define.group(1), []).append(text)
    return {name: texts[0] for name, texts in found.items() if len(texts) == 1 and texts[0] is not None}


def _scaffold_lines(text: str) -> set[int]:
    """The lines of the scaffolding definitions of an `include_asm.h`."""
    directives = _directives(text)
    texts = _text_macros(directives)
    lines: set[int] = set()
    for start, end, directive in directives:
        define = _STATEMENT.fullmatch(directive)
        if not define or define.group("name") not in _NAMES:
            continue
        params = [p.strip() for p in define.group("params").split(",") if p.strip()]
        assembled = _assembled(define.group("template"), params, texts)
        if assembled is not None and all(_DIRECTIVES.fullmatch(line.strip()) for line in assembled.split("\n")):
            lines.update(range(line_of(text, start), line_of(text, end) + 1))
    return lines


def without_scaffold(text: str, hits: list[Hit], name: str) -> list[Hit]:
    """The hits of one file without the inline assembly of its INCLUDE_ASM scaffolding definitions."""
    if name != HEADER:
        return hits
    lines = _scaffold_lines(text)
    return [h for h in hits if h.rule != "cheat.inline-asm" or h.line not in lines]


def without_exempt_asm(text: str, hits: list[Hit], listed: Mapping[str, frozenset[str]], source: str) -> list[Hit]:
    """The hits of one file without the inline assembly of its hand-written routines and its scaffolding."""
    return without_scaffold(text, without_hand_written(text, hits, listed, source), PurePosixPath(source).name)
