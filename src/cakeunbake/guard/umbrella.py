"""The check umbrella: run every guardrail of a decomp repository.

A decomp has `cakeunbake.toml`. A tree without it is refused: games and libraries are checked by `motech_guard`.
The guards are hygiene, lint, the phase structure and claim rules, the canonical README rules, the wiki rules and the
spec rules (fresh generated handbook, `@behavior` on every public function and struct).
"""

from __future__ import annotations

import stat
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from cakeunbake import plugin as plugins
from cakeunbake.guard import hygiene, readme, spec, stubs, wiki
from cakeunbake.guard.finding import Finding
from cakeunbake.guard.lint import lint
from cakeunbake.guard.phase import phases, structure_findings
from cakeunbake.project import FILE_NAME, ProjectError, load

HOOK_MARKER = "# cakeunbake pre-push hook"


@dataclass
class Outcome:
    name: str
    findings: list[Finding]

    def lines(self) -> list[str]:
        return [f.text() for f in self.findings] + [f"{self.name}: {len(self.findings)} findings"]


def _lint(root: Path) -> list[Finding]:
    project = load(root)
    report = lint(project, plugins.load(project.console))
    return [Finding(f.rule, f"{f.path}:{f.line}", f.message) for f in report.errors]


def _structure(root: Path) -> list[Finding]:
    project = load(root)
    recipes = sorted((root / "recipes").glob("*.toml")) if (root / "recipes").is_dir() else []
    try:
        states = phases(project, plugins.load(project.console), recipes)
    except FileNotFoundError as error:
        return [Finding("phase.state", str(error.filename or "build"), "the phase state cannot be read, build first")]
    return structure_findings(project, states)


def _spec(root: Path) -> list[Finding]:
    project = load(root)
    return spec.check(root, spec.project_sources(project), overview=spec.overview_of(project))


def tree_findings(root: Path) -> list[Finding]:
    """The hygiene of the tracked tree of a decomp: its files and the stubs of its data only units.

    No commit is read, so a tree can be checked before its commit is written.
    """
    if not (root / FILE_NAME).is_file():
        raise ProjectError(f"{root} has no {FILE_NAME}: hygiene reads decomps only")
    return hygiene.file_findings(root, hygiene.tracked_files(root)) + stubs.check(load(root))


def run(root: Path) -> list[Outcome]:
    """Every guard of a decomp repository, in a fixed order.

    @param root the repository folder
    @return one outcome per guard
    """
    if not (root / FILE_NAME).is_file():
        raise ProjectError(f"{root} has no {FILE_NAME}: check reads decomps only, motech_guard checks native code")
    plan: list[tuple[str, Callable[[], list[Finding]]]] = [
        ("hygiene", lambda: tree_findings(root) + hygiene.commit_findings(root)),
        ("lint", lambda: _lint(root)),
        ("phase", lambda: _structure(root)),
        ("readme", lambda: readme.check(root)),
        ("wiki", lambda: wiki.check(root, load(root).map_link)),
        ("spec", lambda: _spec(root)),
    ]
    return [Outcome(name, guard()) for name, guard in plan]


def report(root: Path) -> tuple[list[str], int]:
    """The lines to print and the exit code: 1 when any guard found anything."""
    outcomes = run(root)
    lines: list[str] = []
    for outcome in outcomes:
        lines += outcome.lines()
    total = sum(len(o.findings) for o in outcomes)
    lines.append(f"check: {total} findings")
    return lines, 1 if total else 0


def hook_text(python: str) -> str:
    """The pre-push hook: it runs `cakeunbake check` for the repository being pushed and blocks on any finding."""
    return (
        "#!/bin/sh\n"
        f"{HOOK_MARKER}\n"
        "set -e\n"
        "root=$(git rev-parse --show-toplevel)\n"
        f'exec "{python}" -m cakeunbake --project "$root" check\n'
    )


# @PersistentWrite: git runs the hook before each push
def install_hook(root: Path, python: str | None = None) -> Path:
    """Write the pre-push hook of a repository. A hook that is not ours is refused, never replaced."""
    if not hygiene.is_repository(root):
        raise ProjectError(f"{root} is not the top folder of a git repository, so there is no hook to install")
    done = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--git-path", "hooks"], capture_output=True, text=True, check=True
    )
    folder = Path(done.stdout.strip())
    folder = folder if folder.is_absolute() else root / folder
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "pre-push"
    if path.exists() and HOOK_MARKER not in path.read_text(errors="replace"):
        raise ProjectError(f"{path} is a hook this tool did not write, move it away first")
    path.write_text(hook_text(python or sys.executable))
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path
