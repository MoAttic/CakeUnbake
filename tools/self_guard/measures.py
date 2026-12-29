"""The size rules: lines, statements, parameters, nesting and the two complexities of a function, and file lengths."""

from __future__ import annotations

import ast
from collections.abc import Iterator

from self_guard.config import Config, Limits
from self_guard.finding import Finding
from self_guard.source import SCOPES, Function, PythonFile, TextFile, Tree, has_docstring, own_nodes

BRANCHES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.IfExp)
BLOCKS = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try, ast.TryStar, ast.Match)


def lines_of(function: Function) -> int:
    """The lines from `def` to the last one, without the docstring."""
    first = function.body[0]
    total = (function.end_lineno or function.lineno) - function.lineno + 1
    return total - ((first.end_lineno or first.lineno) - first.lineno + 1) if has_docstring(function) else total


def statements_of(function: Function) -> int:
    """The statements of the body, without the docstring. A nested function counts as one."""
    total = sum(isinstance(node, ast.stmt) for node in own_nodes(function))
    return total - has_docstring(function)


def parameters_of(function: Function) -> int:
    """The parameters a caller sees, so `self` and `cls` do not count."""
    spec = function.args
    every = [*spec.posonlyargs, *spec.args, *spec.kwonlyargs, *(one for one in (spec.vararg, spec.kwarg) if one)]
    return sum(one.arg not in ("self", "cls") for one in every)


def cyclomatic(function: Function) -> int:
    """One, plus each branch, loop, handler, case, comprehension part, `and` and `or`."""
    total = 1
    for node in own_nodes(function):
        if isinstance(node, BRANCHES):
            total += 1
        elif isinstance(node, ast.BoolOp):
            total += len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            total += 1 + len(node.ifs)
        elif isinstance(node, ast.match_case):
            total += not _is_wildcard(node)
    return total


def _is_wildcard(case: ast.match_case) -> bool:
    return isinstance(case.pattern, ast.MatchAs) and case.pattern.pattern is None and case.guard is None


def _is_elif(parent: ast.AST, child: ast.AST) -> bool:
    return isinstance(parent, ast.If) and isinstance(child, ast.If) and parent.orelse == [child]


def nesting(node: ast.AST, depth: int = 0) -> int:
    """How deep the blocks below a node nest. An `elif` lies as deep as its `if`."""
    deepest = depth
    for child in ast.iter_child_nodes(node):
        if isinstance(child, SCOPES):
            continue
        inner = depth + (isinstance(child, BLOCKS) and not _is_elif(node, child))
        deepest = max(deepest, nesting(child, inner))
    return deepest


def cognitive(function: Function) -> int:
    """How hard the control flow is to follow: a break of the flow costs one, and one more for each level it is in."""
    return sum(_cost(function, child, 0) for child in ast.iter_child_nodes(function))


def _cost(parent: ast.AST, node: ast.AST, depth: int) -> int:
    """The cost of a node and all below it. `depth` counts the structures around it."""
    if isinstance(node, SCOPES):
        return 0
    if isinstance(node, ast.If):
        return _cost_if(parent, node, depth)
    if isinstance(node, ast.BoolOp):
        return 1 + _cost_all(node, ast.iter_child_nodes(node), depth)
    if isinstance(node, ast.For | ast.AsyncFor | ast.While):
        head = [child for child in ast.iter_child_nodes(node) if child not in (*node.body, *node.orelse)]
        body = _cost_all(node, [*node.body, *node.orelse], depth + 1)
        return 1 + depth + bool(node.orelse) + _cost_all(node, head, depth) + body
    if isinstance(node, ast.IfExp | ast.ExceptHandler | ast.Match):
        return 1 + depth + _cost_all(node, ast.iter_child_nodes(node), depth + 1)
    return _cost_all(node, ast.iter_child_nodes(node), depth + isinstance(node, ast.Lambda))


def _cost_all(parent: ast.AST, nodes: Iterator[ast.AST] | list[ast.expr | ast.stmt] | list[ast.AST], depth: int) -> int:
    return sum(_cost(parent, node, depth) for node in nodes)


def _cost_if(parent: ast.AST, node: ast.If, depth: int) -> int:
    """An `if` costs its depth. An `elif` and an `else` cost one each, wherever they lie."""
    chained = _is_elif(parent, node)
    here = depth - 1 if chained else depth
    total = 1 if chained else 1 + here
    total += _cost(node, node.test, here) + sum(_cost(node, child, here + 1) for child in node.body)
    total += sum(_cost(node, child, here + 1) for child in node.orelse)
    has_else = bool(node.orelse) and not _is_elif(node, node.orelse[0])
    return total + has_else


def _measured(function: Function, limits: Limits) -> list[tuple[str, int, int, str]]:
    return [
        ("clean.function-lines", lines_of(function), limits.function_lines, "lines"),
        ("clean.function-statements", statements_of(function), limits.function_statements, "statements"),
        ("clean.parameters", parameters_of(function), limits.parameters, "parameters"),
        ("clean.nesting", nesting(function), limits.nesting, "levels of nesting"),
        ("clean.cyclomatic", cyclomatic(function), limits.cyclomatic, "paths"),
        ("clean.cognitive", cognitive(function), limits.cognitive, "points of cognitive complexity"),
    ]


def function_findings(file: PythonFile, limits: Limits) -> list[Finding]:
    """Every measure of every function that lies over its limit. The amount is what lies over."""
    return [
        Finding(file.path, function.lineno, rule, f"{function.name} has {real} {unit} of at most {limit}", real - limit)
        for function in file.functions
        for rule, real, limit, unit in _measured(function, limits)
        if real > limit
    ]


def _length(file: TextFile, limit: int) -> list[Finding]:
    real = len(file.lines)
    message = f"the file has {real} lines of at most {limit}"
    return [Finding(file.path, 1, "clean.file-lines", message, real - limit)] if real > limit else []


def check(tree: Tree, config: Config) -> list[Finding]:
    """The size rules over the sources, and the length of every source, test and docs page."""
    limits = config.limits
    out = [finding for file in tree.source for finding in function_findings(file, limits)]
    kinds = ((tree.source, limits.source_lines), (tree.tests, limits.test_lines), (tree.docs, limits.doc_lines))
    for files, limit in kinds:
        out += [finding for file in files for finding in _length(file, limit)]
    return out
