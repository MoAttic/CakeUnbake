"""The expression rules: boolean chains, stacked ternaries, repeated strings and numbers with no name."""

from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Iterator

from self_guard.config import Config, Limits
from self_guard.finding import Finding
from self_guard.source import PythonFile, Tree, own_nodes

PLAIN_NUMBERS = (0, 1, 2, 0.5)
JOINED = (ast.BoolOp, ast.UnaryOp, ast.Compare, ast.BinOp, ast.IfExp, ast.NamedExpr)


def _operators(node: ast.expr) -> Iterator[ast.BoolOp]:
    """The `and` and `or` nodes of one expression. A call argument or a comprehension is an expression of its own."""
    if isinstance(node, ast.BoolOp):
        yield node
    if isinstance(node, JOINED):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                yield from _operators(child)


def boolean_findings(file: PythonFile, limits: Limits) -> list[Finding]:
    """Expressions with too many `and` or `or`, or with both."""
    out: list[Finding] = []
    seen: set[int] = set()
    for node in ast.walk(file.tree):
        if not isinstance(node, ast.BoolOp) or id(node) in seen:
            continue
        chain = list(_operators(node))
        seen |= {id(one) for one in chain}
        ands = sum(len(one.values) - 1 for one in chain if isinstance(one.op, ast.And))
        ors = sum(len(one.values) - 1 for one in chain if isinstance(one.op, ast.Or))
        too_long = max(ands, ors) > limits.boolean_operators
        if too_long or (ands and ors):
            message = f"{ands} `and` with {ors} `or` in one expression, name a bool for each part"
            out.append(Finding(file.path, node.lineno, "clean.boolean-chain", message))
    return out


def _statement_ternaries(statement: ast.stmt) -> int:
    """The conditional expressions of a statement, without those of the statements inside it."""
    waiting = list(ast.iter_child_nodes(statement))
    total = 0
    while waiting:
        node = waiting.pop()
        if not isinstance(node, ast.stmt):
            total += isinstance(node, ast.IfExp)
            waiting.extend(ast.iter_child_nodes(node))
    return total


def ternary_findings(file: PythonFile, limits: Limits) -> list[Finding]:
    """Statements that stack conditional expressions."""
    return [
        Finding(file.path, node.lineno, "clean.ternary", f"{total} conditional expressions in one statement")
        for node in ast.walk(file.tree)
        if isinstance(node, ast.stmt) and (total := _statement_ternaries(node)) > limits.ternaries
    ]


def _string_parts(tree: ast.Module) -> set[int]:
    """The `id` of each piece of an f-string and of each string in a type annotation of `Literal`."""
    out: set[int] = set()
    for node in ast.walk(tree):
        pieces = isinstance(node, ast.JoinedStr)
        if pieces or (isinstance(node, ast.Subscript) and ast.unparse(node.value).endswith("Literal")):
            out |= {id(child) for child in ast.walk(node) if isinstance(child, ast.Constant)}
    return out


def literal_findings(file: PythonFile, limits: Limits) -> list[Finding]:
    """Strings a file writes too often. The amount is each copy past the limit."""
    places: dict[str, list[int]] = defaultdict(list)
    skipped = file.docstrings | _string_parts(file.tree)
    for node in ast.walk(file.tree):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str) or id(node) in skipped:
            continue
        if len(node.value) >= limits.literal_length:
            places[node.value].append(node.lineno)
    return [
        Finding(
            file.path,
            min(lines),
            "clean.repeated-literal",
            f"{text!r} stands {len(lines)} times of at most {limits.literal_repeats}, name it once",
            len(lines) - limits.literal_repeats,
        )
        for text, lines in places.items()
        if len(lines) > limits.literal_repeats
    ]


def number_findings(file: PythonFile) -> list[Finding]:
    """Numbers inside a function that have no name. A default names its number by the parameter."""
    out: list[Finding] = []
    for function in file.functions:
        spec = function.args
        defaults = [node for node in (*spec.defaults, *spec.kw_defaults) if node is not None]
        named = {id(node) for default in defaults for node in ast.walk(default)}
        for node in own_nodes(function):
            if not isinstance(node, ast.Constant) or type(node.value) not in (int, float):
                continue
            if id(node) not in named and node.value not in PLAIN_NUMBERS:
                message = f"{node.value} has no name, write a constant of the module"
                out.append(Finding(file.path, node.lineno, "clean.magic-number", message))
    return out


def check(tree: Tree, config: Config) -> list[Finding]:
    """Every expression rule over the sources."""
    limits = config.limits
    out: list[Finding] = []
    for file in tree.source:
        out += boolean_findings(file, limits)
        out += ternary_findings(file, limits)
        out += literal_findings(file, limits)
        out += number_findings(file)
    return out
