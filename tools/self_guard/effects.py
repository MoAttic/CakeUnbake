"""The effect rules: no read of the environment, and a reason beside every write to the disk.

A write states its reason as `@PersistentWrite: <why the file must stay>`. The note stands in a comment on the lines of
the call, in the comment right above its statement, in the comment right above its function, or in the docstring of
that function. A file below the temporary directory of the system needs no note.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cached_property

from self_guard.config import Config
from self_guard.finding import Finding
from self_guard.source import Function, PythonFile, Tree, dotted, has_docstring, own_nodes

ENVIRONMENT = frozenset({"environ", "environb", "getenv", "getenvb"})
NOTE = re.compile(r"@PersistentWrite\b(?::[ \t]*(?P<reason>\w.*))?")
METHOD_WRITE = re.compile(r"write_(?:text|bytes)|mkdir|touch|rename|(?:sym|hard)link_to")
FUNCTION_WRITE = re.compile(
    r"os\.(?:renames?|replace|makedirs|mkdir|link|symlink|truncate|mkfifo|mknod)"
    r"|shutil\.(?:copy2?|copyfile|copytree|move|unpack_archive|make_archive)"
    r"|(?:sqlite3\.connect|shelve\.open|dbm\.open)"
)
OPEN_FLAGS = re.compile(r"\bO_(?:WRONLY|RDWR|CREAT|APPEND|TRUNC)\b")
WRITE_MODE = re.compile(r"[rbt]*[wax+][rwaxbt+]*")
BUILTIN_OPEN = ("open", "io.open")


def environment_findings(file: PythonFile, rule: str) -> list[Finding]:
    """Every read of the process environment."""
    out: list[Finding] = []
    for node in ast.walk(file.tree):
        names: set[str] = set()
        if isinstance(node, ast.Attribute) and dotted(node).startswith("os."):
            names = {node.attr}
        elif isinstance(node, ast.ImportFrom) and node.module == "os":
            names = {one.name for one in node.names}
        for name in sorted(names & ENVIRONMENT):
            message = f"os.{name} reads the process environment, take the value as an argument"
            out.append(Finding(file.path, getattr(node, "lineno", 1), rule, message))
    return out


def _mode(call: ast.Call, position: int) -> ast.expr | None:
    """The mode argument of an `open`."""
    if len(call.args) > position:
        return call.args[position]
    return next((one.value for one in call.keywords if one.arg == "mode"), None)


def _is_open_write(call: ast.Call, name: str) -> bool:
    if name == "os.open":
        return bool(OPEN_FLAGS.search(ast.unparse(call)))
    mode = _mode(call, 1 if name in BUILTIN_OPEN else 0)
    if isinstance(mode, ast.Constant):
        return bool(WRITE_MODE.fullmatch(str(mode.value)))
    return name in BUILTIN_OPEN and mode is not None


def is_write(call: ast.Call) -> bool:
    """True for a call that creates, changes, renames or links a file or folder."""
    name = dotted(call.func)
    if FUNCTION_WRITE.fullmatch(name):
        return True
    method = call.func.attr if isinstance(call.func, ast.Attribute) else ""
    if "open" in (name, method):
        return _is_open_write(call, name)
    # `str.replace` takes two arguments and `datetime.replace` takes keywords, so one plain argument is a path.
    is_path_replace = method == "replace" and len(call.args) == 1 and not call.keywords
    return is_path_replace or bool(METHOD_WRITE.fullmatch(method))


def _root_name(node: ast.expr) -> str:
    """The variable a path expression starts from: `a` of `a / "b"`, `a.name`, `Path(a)` and `a + "x"`."""
    if isinstance(node, ast.Call):
        return _root_name(node.args[0] if node.args else node.func)
    if isinstance(node, ast.BinOp):
        return _root_name(node.left)
    if isinstance(node, ast.Attribute):
        return _root_name(node.value)
    return node.id if isinstance(node, ast.Name) else ""


def _bindings(scope: ast.AST) -> Iterator[tuple[str, ast.expr]]:
    """Each plain variable a scope binds, with the expression it takes."""
    for node in own_nodes(scope):
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            yield node.targets[0].id, node.value
        elif isinstance(node, ast.withitem) and isinstance(node.optional_vars, ast.Name):
            yield node.optional_vars.id, node.context_expr


def _is_temporary(value: ast.expr, names: set[str]) -> bool:
    """True for a call of `tempfile` that names no folder of its own, and for a path below a temporary one."""
    if isinstance(value, ast.Call) and dotted(value.func).startswith("tempfile."):
        return all(one.arg != "dir" for one in value.keywords)
    return _root_name(value) in names


def temporary_names(scope: ast.AST) -> set[str]:
    """The variables of a scope that hold a path below the temporary directory of the system."""
    names: set[str] = set()
    bound = list(_bindings(scope))
    # Each pass can follow one more step from a variable to the next.
    for _ in bound:
        names |= {name for name, value in bound if _is_temporary(value, names)}
    return names


def _target(call: ast.Call) -> ast.expr:
    """The path a write goes to: the last argument of a rename or copy, the first of `open`, else the object."""
    name = dotted(call.func)
    if name in (*BUILTIN_OPEN, "os.open") and call.args:
        return call.args[0]
    if FUNCTION_WRITE.fullmatch(name) and call.args:
        return call.args[-1]
    return call.func


@dataclass
class Notes:
    """The `@PersistentWrite` notes of a file and which of them speak for a write."""

    file: PythonFile
    used: set[int] = field(default_factory=set)

    @cached_property
    def reasons(self) -> dict[int, str]:
        """The reason of each note by its line, in comments and docstrings."""
        texts = dict(self.file.comments)
        for node in ast.walk(self.file.tree):
            if isinstance(node, ast.Constant) and id(node) in self.file.docstrings:
                texts |= {line: self.file.lines[line - 1] for line in _span(node)}
        marked = ((line, NOTE.search(text)) for line, text in texts.items())
        return {line: note["reason"] or "" for line, note in marked if note}

    def _above(self, line: int) -> Iterator[int]:
        """The lines of the comment block right above a line."""
        line -= 1
        while line in self.file.comments and self.file.lines[line - 1].lstrip().startswith("#"):
            yield line
            line -= 1

    def _places(self, call: ast.Call, statement: ast.stmt, owner: Function | None) -> Iterator[int]:
        yield from _span(call)
        yield from self._above(statement.lineno)
        if owner is None:
            return
        yield from self._above(min([owner.lineno, *(one.lineno for one in owner.decorator_list)]))
        if has_docstring(owner):
            yield from _span(owner.body[0])

    def speak_for(self, call: ast.Call, statement: ast.stmt, owner: Function | None) -> bool:
        """True when a note stands where it speaks for this write."""
        found = {line for line in self._places(call, statement, owner) if line in self.reasons}
        self.used |= found
        return bool(found)


def _span(node: ast.expr | ast.stmt) -> range:
    return range(node.lineno, (node.end_lineno or node.lineno) + 1)


def _writes(scope: ast.AST) -> Iterator[tuple[ast.Call, ast.stmt]]:
    """Each write a scope makes itself, with the innermost statement that holds it."""
    waiting: list[tuple[ast.AST, ast.stmt | None]] = [(one, None) for one in ast.iter_child_nodes(scope)]
    while waiting:
        node, statement = waiting.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if isinstance(node, ast.stmt):
            statement = node
        if isinstance(node, ast.Call) and statement is not None and is_write(node):
            yield node, statement
        waiting.extend((one, statement) for one in ast.iter_child_nodes(node))


def write_findings(file: PythonFile) -> list[Finding]:
    """Writes with no note, notes with no reason and notes with no write."""
    notes = Notes(file)
    out: list[Finding] = []
    owners: list[Function | None] = [None, *file.functions]
    for owner in owners:
        scope = owner or file.tree
        temporary = temporary_names(scope)
        for call, statement in _writes(scope):
            is_noted = notes.speak_for(call, statement, owner)
            if not is_noted and _root_name(_target(call)) not in temporary:
                message = f"{ast.unparse(call.func)} writes to the disk, say why with `@PersistentWrite: <reason>`"
                out.append(Finding(file.path, call.lineno, "effect.persistent-write", message))
    for line, reason in notes.reasons.items():
        if not reason:
            out.append(Finding(file.path, line, "effect.write-note", "the note gives no reason"))
        elif line not in notes.used:
            out.append(Finding(file.path, line, "effect.write-note", "the note speaks for no write"))
    return out


def check(tree: Tree, config: Config) -> list[Finding]:
    """The effect rules over the sources."""
    readers = [file for file in tree.source if file.path not in config.effects.env_allow]
    out = [finding for file in readers for finding in environment_findings(file, "effect.env-forbidden")]
    return out + [finding for file in tree.source for finding in write_findings(file)]
