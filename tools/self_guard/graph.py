"""The import rules: the module graph of the core, plugins that know the core alone, and no package from outside."""

from __future__ import annotations

import ast
import sys
import tomllib
from collections.abc import Iterator
from fnmatch import fnmatch
from graphlib import CycleError, TopologicalSorter
from pathlib import PurePosixPath
from typing import NamedTuple

from self_guard.config import Config, Graph, Module
from self_guard.finding import Finding, GuardError
from self_guard.source import PythonFile, TextFile, Tree, dotted


class Import(NamedTuple):
    """One imported module: its dotted name, the line and whether only a type checker reads it."""

    name: str
    line: int
    typing: bool


class Package(NamedTuple):
    """An import package: its folder, its name and the packages it may import besides itself."""

    folder: str
    name: str
    allowed: frozenset[str]


def dotted_name(path: str, folder: str) -> str:
    """The dotted module name of a file, where `folder` is the folder of its top package."""
    inner = PurePosixPath(path).relative_to(PurePosixPath(folder).parent).with_suffix("")
    parts = inner.parts[:-1] if inner.name == "__init__" else inner.parts
    return ".".join(parts)


def _typing_nodes(tree: ast.Module) -> set[int]:
    """The `id` of each node under `if TYPE_CHECKING:`."""
    guarded = [n for n in ast.walk(tree) if isinstance(n, ast.If) and dotted(n.test).endswith("TYPE_CHECKING")]
    return {id(node) for block in guarded for one in block.body for node in ast.walk(one)}


def _base(node: ast.ImportFrom, module: str, is_package: bool) -> str | None:
    """The absolute name an import starts from, or None when it climbs out of its top package."""
    if not node.level:
        return node.module or ""
    parts = module.split(".") if is_package else module.split(".")[:-1]
    kept = len(parts) - (node.level - 1)
    if kept < 1:
        return None
    return ".".join([*parts[:kept], *([node.module] if node.module else [])])


def imports(file: PythonFile, module: str, known: frozenset[str]) -> Iterator[Import]:
    """Each import of a file. `from a import b` names `a.b` when that is a known module. A climb has an empty name."""
    typed = _typing_nodes(file.tree)
    is_package = file.path.endswith("/__init__.py")
    for node in file.nodes:
        if isinstance(node, ast.Import):
            yield from (Import(one.name, node.lineno, id(node) in typed) for one in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _base(node, module, is_package) or ""
            names = {f"{base}.{one.name}" if f"{base}.{one.name}" in known else base for one in node.names}
            yield from (Import(name, node.lineno, id(node) in typed) for name in sorted(names))


def _packages(tree: Tree, graph: Graph) -> list[Package]:
    """The core, each plugin and each tool, by the folder that holds its files."""
    folders = {str(parent) for file in tree.source for parent in PurePosixPath(file.path).parents}
    core = PurePosixPath(graph.core).name
    out = [Package(graph.core, core, frozenset())]
    for patterns, allowed in ((graph.plugins, frozenset({core})), (graph.tools, frozenset({"pytest", "_pytest"}))):
        for pattern in patterns:
            depth = pattern.count("/")
            named = [f for f in folders if f.count("/") == depth and fnmatch(f, pattern)]
            out += [Package(folder, PurePosixPath(folder).name, allowed) for folder in sorted(named)]
    return out


def _package_of(path: str, packages: list[Package]) -> Package:
    found = next((one for one in packages if path.startswith(one.folder + "/")), None)
    if found is None:
        raise GuardError(f"{path} lies in no package of the graph")
    return found


def package_findings(tree: Tree, graph: Graph) -> list[Finding]:
    """Imports that leave a package for anything but the standard library and the packages it may know."""
    packages = _packages(tree, graph)
    ours = {one.name for one in packages}
    out: list[Finding] = []
    for file in tree.source:
        package = _package_of(file.path, packages)
        for one in imports(file, dotted_name(file.path, package.folder), frozenset()):
            top = one.name.partition(".")[0]
            if top in {package.name, *package.allowed} or top in sys.stdlib_module_names:
                continue
            rule, what = "graph.third-party", f"{top} is not in the standard library"
            if not top:
                rule, what = "graph.climb", f"a relative import leaves {package.name}"
            elif top in ours:
                rule, what = "graph.package", f"{package.name} may not import {top}"
            out.append(Finding(file.path, one.line, rule, what))
    return out


def _core_files(tree: Tree, graph: Graph) -> dict[str, PythonFile]:
    """The files of the core by their dotted names."""
    inside = [file for file in tree.source if file.path.startswith(graph.core + "/")]
    return {dotted_name(file.path, graph.core): file for file in inside}


def _owners(files: dict[str, PythonFile], config: Config) -> tuple[dict[str, Module], list[Finding]]:
    """The module of the graph that owns each dotted name of the core, and the files that have none or two."""
    owners: dict[str, Module] = {}
    out: list[Finding] = []
    for name, file in files.items():
        inner = file.path.removeprefix(config.graph.core + "/")
        named = [one for one in config.module if any(fnmatch(inner, pattern) for pattern in one.files)]
        if len(named) == 1:
            owners[name] = named[0]
        else:
            message = f"the file is in {len(named)} modules of the config, name it in one"
            out.append(Finding(file.path, 1, "graph.unclassified", message))
    return owners, out


def _allowed(module: Module, one: Import, target: str) -> bool:
    known = (module.name, *module.uses, *(module.types if one.typing else ()))
    return target in known


def module_findings(tree: Tree, config: Config) -> list[Finding]:
    """Imports of the core that the graph of the config does not list, and listed ones that no file needs."""
    files = _core_files(tree, config.graph)
    owners, out = _owners(files, config)
    known = frozenset(files)
    used: set[tuple[str, str]] = set()
    for name, module in owners.items():
        targets = [(one, owners[one.name].name) for one in imports(files[name], name, known) if one.name in owners]
        used |= {(module.name, target) for _, target in targets}
        for one, target in targets:
            if not _allowed(module, one, target):
                message = f"module {module.name} may not import module {target} ({one.name})"
                out.append(Finding(files[name].path, one.line, "graph.module", message))
    listed = [(one.name, target) for one in config.module for target in (*one.uses, *one.types)]
    unused = [edge for edge in listed if edge not in used]
    return out + [_config_finding("graph.unused-edge", f"no file of {a} imports {b}") for a, b in unused]


def _config_finding(rule: str, message: str) -> Finding:
    return Finding("tools/self_guard.toml", 1, rule, message)


def cycle_findings(config: Config) -> list[Finding]:
    """A cycle among the modules the config lists. Imports for types alone never run, so they make none."""
    names = {one.name for one in config.module}
    strange = sorted({target for one in config.module for target in (*one.uses, *one.types)} - names)
    if strange:
        raise GuardError(f"the graph uses the module {strange[0]}, which it does not list")
    try:
        TopologicalSorter({one.name: one.uses for one in config.module}).prepare()
    except CycleError as error:
        return [_config_finding("graph.cycle", " imports ".join(error.args[1]))]
    return []


def manifest_findings(files: list[TextFile], graph: Graph) -> list[Finding]:
    """A core with any runtime dependency, or a plugin with one besides the core."""
    core = PurePosixPath(graph.core).name
    out: list[Finding] = []
    for file in files:
        project = tomllib.loads(file.text).get("project", {})
        wanted = [] if project.get("name") == core else [core]
        if project.get("dependencies") != wanted:
            message = f"the runtime dependencies are not exactly {wanted}"
            out.append(Finding(file.path, 1, "graph.dependency", message))
    return out


def check(tree: Tree, config: Config) -> list[Finding]:
    """Every import rule."""
    out = cycle_findings(config) + package_findings(tree, config.graph) + module_findings(tree, config)
    return out + manifest_findings(tree.manifests, config.graph)
