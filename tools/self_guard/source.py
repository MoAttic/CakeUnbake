"""The files the guard reads: Python sources with their syntax tree and comments, and plain text files."""

from __future__ import annotations

import ast
import io
import tokenize
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cache, cached_property
from pathlib import Path

from self_guard.config import Config
from self_guard.finding import GuardError

type Function = ast.FunctionDef | ast.AsyncFunctionDef
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass(frozen=True)
class TextFile:
    """A tracked text file by its path from the root."""

    path: str
    text: str

    @cached_property
    def lines(self) -> list[str]:
        """The lines without their ends."""
        return self.text.splitlines()


@dataclass(frozen=True)
class PythonFile(TextFile):
    """A Python file. A syntax error stops the guard, for no rule can read such a file."""

    @cached_property
    def tree(self) -> ast.Module:
        """The syntax tree."""
        try:
            return ast.parse(self.text)
        except SyntaxError as error:
            raise GuardError(f"{self.path}:{error.lineno}: {error.msg}") from error

    @cached_property
    def nodes(self) -> tuple[ast.AST, ...]:
        """Every node of the tree, an outer one before the ones inside it."""
        return tuple(ast.walk(self.tree))

    @cached_property
    def comments(self) -> dict[int, str]:
        """The text of the comment on each line that has one."""
        tokens = tokenize.generate_tokens(io.StringIO(self.text).readline)
        return {token.start[0]: token.string for token in tokens if token.type == tokenize.COMMENT}

    @cached_property
    def functions(self) -> list[Function]:
        """Every function and method, nested ones included."""
        return [node for node in self.nodes if isinstance(node, FUNCTIONS)]

    @cached_property
    def docstrings(self) -> set[int]:
        """The `id` of each docstring node."""
        owners = [self.tree, *(node for node in self.nodes if isinstance(node, SCOPES))]
        return {id(text) for owner in owners if (text := docstring_of(owner)) is not None}


@dataclass(frozen=True)
class Tree:
    """Every file one run of the guard reads."""

    source: list[PythonFile] = field(default_factory=list)
    tests: list[PythonFile] = field(default_factory=list)
    text: list[TextFile] = field(default_factory=list)
    docs: list[TextFile] = field(default_factory=list)
    manifests: list[TextFile] = field(default_factory=list)

    @property
    def python(self) -> list[PythonFile]:
        """The sources, then the tests."""
        return [*self.source, *self.tests]


def docstring_of(owner: ast.AST) -> ast.Constant | None:
    """The docstring a module, class or function starts with."""
    body = getattr(owner, "body", None)
    first = body[0] if isinstance(body, list) and body else None
    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
        return first.value
    return None


def has_docstring(owner: ast.AST) -> bool:
    """True when a module, class or function starts with a docstring."""
    return docstring_of(owner) is not None


@cache
def own_nodes(function: ast.AST) -> tuple[ast.AST, ...]:
    """The nodes below a function, without the inside of a function or class nested in it."""
    found: list[ast.AST] = []
    waiting = list(ast.iter_child_nodes(function))
    while waiting:
        node = waiting.pop()
        found.append(node)
        if not isinstance(node, SCOPES):
            waiting.extend(ast.iter_child_nodes(node))
    return tuple(found)


def dotted(node: ast.AST) -> str:
    """`a.b.c` of a chain of names, or an empty text for any other expression."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        head = dotted(node.value)
        return f"{head}.{node.attr}" if head else ""
    return ""


def _paths(root: Path, patterns: Iterable[str]) -> list[Path]:
    """The files the patterns name, in order. A pattern that names nothing is a fault of the config."""
    found: set[Path] = set()
    for pattern in patterns:
        named = {path for path in root.glob(pattern) if path.is_file()}
        if not named:
            raise GuardError(f"the pattern {pattern} names no file")
        found |= named
    return sorted(found)


def _read[T: TextFile](root: Path, patterns: Iterable[str], kind: type[T]) -> list[T]:
    out = []
    for path in _paths(root, patterns):
        name = path.relative_to(root).as_posix()
        try:
            out.append(kind(name, path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError) as error:
            raise GuardError(f"{name} cannot be read: {error}") from error
    return out


def read_tree(root: Path, config: Config) -> Tree:
    """Every file the config names."""
    paths = config.paths
    return Tree(
        source=_read(root, paths.source, PythonFile),
        tests=_read(root, paths.tests, PythonFile),
        text=_read(root, paths.text, TextFile),
        docs=_read(root, paths.docs, TextFile),
        manifests=_read(root, paths.manifests, TextFile),
    )
