"""The ways the preprocessor conditionals of a piece of code can go, the ones a build takes first."""

from __future__ import annotations

import ast
import operator
import re
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field

from cakeunbake.guard.fields import DIRECTIVE, blank

Path = tuple[tuple[int, int], ...]
"""The branches around a piece of code: the number of each `#if` group and of the branch in it."""
Chosen = dict[int, int]

ALWAYS = frozenset({"_LANGUAGE_C", "__GNUC__"})
"""What every build defines: the code is C and the compiler is GCC."""
_NONE = -1
_DIRECTIVE = re.compile(r"[ \t]*#[ \t]*(\w+)(.*)", re.S)
_DEFINED = re.compile(r"\bdefined\s*(?:\(\s*(\w+)\s*\)|(\w+))")
_NAME = re.compile(r"[A-Za-z_]\w*")
_SUFFIX = re.compile(r"\b(0[xX][0-9a-fA-F]+|\d+)[uUlL]+\b")


@dataclass
class Cut:
    """A piece of code cut at its directives: each part with the branches around it, and each group's conditions."""

    parts: list[tuple[str, int, Path]] = field(default_factory=list)
    groups: list[list[str]] = field(default_factory=list)
    paths: set[Path] = field(default_factory=set)
    _known: dict[tuple[int, frozenset[str]], int] = field(default_factory=dict)

    def names(self) -> set[str]:
        """Every name that a condition asks for."""
        found = {n for group in self.groups for condition in group for n in _NAME.findall(condition)}
        return found - {"defined"}

    def choose(self, defined: frozenset[str]) -> Chosen:
        """The branch each group takes in a build that defines these names."""
        return {number: self.branch(number, defined) for number in range(len(self.groups))}

    def branch(self, group: int, defined: frozenset[str]) -> int:
        """The branch one group takes in a build, or -1 for none."""
        key = (group, defined)
        if key not in self._known:
            found = (n for n, condition in enumerate(self.groups[group]) if _holds(condition, defined))
            self._known[key] = next(found, _NONE)
        return self._known[key]

    def text(self, chosen: Chosen) -> str:
        """The code with every other branch blanked, line by line."""
        return "".join(t if _taken(path, chosen) else _blanked(t) for t, _, path in self.parts)

    def around(self, offset: int) -> Path:
        """The branches around an offset of the code."""
        at = bisect_right(self.parts, offset, key=lambda part: part[1])
        return self.parts[at - 1][2] if at else ()


def cut(code: str) -> Cut:
    """Cut a piece of code at its conditionals. A directive is blanked in the parts."""
    out = Cut()
    stack: list[tuple[Path, int]] = []
    path: Path = ()
    start = 0
    for directive in DIRECTIVE.finditer(code) if "#" in code else ():
        out.parts.append((code[start : directive.start()], start, path))
        out.parts.append((blank(directive), directive.start(), path))
        start = directive.end()
        found = _DIRECTIVE.match(directive.group(0))
        word, rest = found.groups() if found else ("", "")
        if word.startswith("if"):
            stack.append((path, len(out.groups)))
            out.groups.append([_condition(word, rest)])
        elif word.startswith("el") and stack:
            out.groups[stack[-1][1]].append(_condition(word, rest))
        elif word == "endif" and stack:
            path = stack.pop()[0]
            continue
        else:
            continue
        around, number = stack[-1]
        path = (*around, (number, len(out.groups[number]) - 1))
        out.paths.add(path)
    out.parts.append((code[start:], start, path))
    return out


def _condition(word: str, rest: str) -> str:
    if word == "else":
        return "1"
    rest = " ".join(rest.replace("\\\n", " ").split())
    if word.endswith("def"):
        return f"!defined({rest})" if word.endswith("ndef") else f"defined({rest})"
    return rest


def _holds(condition: str, defined: frozenset[str]) -> bool:
    """Whether a condition is true when these names are defined as 1 and no other is."""
    text = _DEFINED.sub(lambda m: "1" if (m.group(1) or m.group(2)) in defined else "0", condition)
    text = _NAME.sub(lambda m: "1" if m.group(0) in defined else "0", _SUFFIX.sub(r"\1", text))
    text = re.sub(r"!(?!=)", " not ", text.replace("&&", " and ").replace("||", " or ")).strip()
    try:
        return bool(_value(ast.parse(text, mode="eval").body))
    except (SyntaxError, ValueError):
        return False


_COMPARE: dict[type[ast.cmpop], Callable[[int, int], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


def _value(node: ast.expr) -> int:
    match node:
        case ast.Constant(value=int(number)):
            return number
        case ast.UnaryOp(op=ast.Not(), operand=inner):
            return not _value(inner)
        case ast.UnaryOp(op=ast.USub(), operand=inner):
            return -_value(inner)
        case ast.BoolOp(op=ast.And(), values=values):
            return all(_value(one) for one in values)
        case ast.BoolOp(values=values):
            return any(_value(one) for one in values)
        case ast.Compare(left=left, ops=[sign], comparators=[right]) if type(sign) in _COMPARE:
            return _COMPARE[type(sign)](_value(left), _value(right))
        case _:
            raise ValueError("the condition is no comparison of numbers")


def builds(names: Iterable[str]) -> Iterator[frozenset[str]]:
    """What a build may define: one of these names, none of them, or all."""
    given = sorted(set(names) - ALWAYS)
    for name in given:
        yield ALWAYS | {name}
    yield ALWAYS
    if len(given) > 1:
        yield ALWAYS | set(given)


def forced(path: Path, count: int) -> Chosen:
    """Every group at its first branch, but for the branches of a path."""
    return dict.fromkeys(range(count), 0) | dict(path)


def covered(paths: Iterable[Path], chosen: Chosen) -> set[Path]:
    """The paths that a choice reads."""
    return {path for path in paths if _taken(path, chosen)}


def _taken(path: Path, chosen: Chosen) -> bool:
    return all(chosen[group] == branch for group, branch in path)


def _blanked(text: str) -> str:
    return re.sub(r"[^\n]", " ", text)
