"""The one inline assembly that is no cheat: a macro that emits one listed instruction and nothing else.

`[guard] hardware_asm` lists the instructions that no compiler emits from C. A macro may name one of them with its
operands. An operand is a parameter of the macro, and the instruction names every operand it is given, so a macro
cannot hold a value in a register for the code around it. A clobber, a named register variable, an operand that is
read and written, and a second instruction all stay a cheat.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from cakeunbake.guard.fields import DIRECTIVE
from cakeunbake.guard.source import Definition, Hit, definitions, line_of, strip

# Read in the stripped text, where the inside of every string is blank.
_OPERAND = r'[ \t]*" *"[ \t]*\([ \t]*\w+[ \t]*\)[ \t]*'
_OPERANDS = rf"(?:{_OPERAND}(?:,{_OPERAND})*|[ \t]*)"
_DEFINE = re.compile(
    r"[ \t]*#[ \t]*define[ \t]+\w+(?:\((?P<params>[\w, \t]*)\))?[ \t]+"
    r"(?:__asm__|__asm|asm)(?:[ \t]+(?:volatile|__volatile__))?"
    rf'[ \t]*\([ \t]*"(?P<instruction> *)"[ \t]*(?P<operands>(?::{_OPERANDS}){{0,2}})\)[ \t]*;?[ \t]*'
)
_CONSTRAINT = re.compile(r'"([^"]*)"[ \t]*\([ \t]*(\w+)[ \t]*\)')
_INSTRUCTION = re.compile(r"(?P<mnemonic>[a-z][a-z0-9.]*)(?:[ \t]+(?P<words>[\w$%,(). \t+-]+))?")
_OUTPUT = re.compile(r"=[a-z]")
_INPUT = re.compile(r"[a-z]")


def _one_instruction(template: str, count: int, hardware: frozenset[str]) -> bool:
    """Whether a template is one listed instruction that names each of its `count` operands."""
    found = _INSTRUCTION.fullmatch(template)
    if not found or found.group("mnemonic") not in hardware:
        return False
    words = found.group("words") or ""
    named = re.findall(r"%(\d+)", words)
    return words.count("%") == len(named) and {int(n) for n in named} == set(range(count))


def _plain_operands(operands: str, params: str | None) -> int | None:
    """The number of operands, or None when one is no parameter or takes another constraint than a plain one."""
    names = []
    for side, constraint in zip(operands.split(":")[1:], (_OUTPUT, _INPUT), strict=False):
        for text, name in _CONSTRAINT.findall(side):
            if not constraint.fullmatch(text):
                return None
            names.append(name)
    wanted = [p.strip() for p in (params or "").split(",") if p.strip()]
    return len(names) if sorted(names) == sorted(wanted) else None


def hardware_defines(text: str, hardware: frozenset[str]) -> list[tuple[int, int]]:
    """The spans of the macros of a C file that hold one listed hardware instruction and nothing else."""
    out = []
    for directive in DIRECTIVE.finditer(strip(text)):
        found = _DEFINE.fullmatch(directive.group(0))
        if not found:
            continue
        raw = text[directive.start() : directive.end()]
        count = _plain_operands(raw[slice(*found.span("operands"))], found.group("params"))
        if count is not None and _one_instruction(raw[slice(*found.span("instruction"))], count, hardware):
            out.append(directive.span())
    return out


def bodies(code: str, names: frozenset[str]) -> list[Definition]:
    """The definitions with a body of the named functions in stripped code."""
    return [d for d in definitions(code) if d.body and d.name in names]


def without_hand_written(text: str, hits: list[Hit], listed: Mapping[str, frozenset[str]], source: str) -> list[Hit]:
    """The hits of one source without the inline assembly inside its `[guard] hand_written` routines."""
    names = listed.get(source, frozenset())
    if not names:
        return hits
    code = strip(text)
    spans = [(line_of(code, d.start), line_of(code, d.end)) for d in bodies(code, names)]
    return [h for h in hits if h.rule != "cheat.inline-asm" or not any(a <= h.line <= b for a, b in spans)]
