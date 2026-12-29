"""The command: `python -m self_guard [--ruff REPORT] [--baseline | --shrink | --against REVISION | --digest WORD]`."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from self_guard import baseline, boundary, duplicate, effects, expressions, graph, measures, ruff, testrules, words
from self_guard.config import Config, load
from self_guard.finding import Finding, GuardError
from self_guard.source import Tree, read_tree

UTF8 = "utf-8"
RULES = (measures, expressions, duplicate, graph, boundary, effects, words, testrules)


def check(tree: Tree, config: Config) -> list[Finding]:
    """Every finding of every rule."""
    return [finding for rules in RULES for finding in rules.check(tree, config)]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="self_guard", description="Check the Python source of this repository.")
    parser.add_argument("--ruff", type=Path, metavar="REPORT", help="a JSON report of ruff to hold to the baseline")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--baseline", action="store_true", help="print the baseline of the present debt")
    mode.add_argument("--shrink", action="store_true", help="lower the baseline to the present debt, never raise it")
    mode.add_argument("--against", metavar="REVISION", help="refuse a baseline that rose since a git revision")
    mode.add_argument("--digest", metavar="WORD", help="print the config entry of a refused word")
    return parser


def _held(root: Path, config: Config) -> dict[tuple[str, str], int]:
    try:
        return baseline.parse((root / config.baseline).read_text(encoding=UTF8))
    except OSError as error:
        raise GuardError(f"{config.baseline} cannot be read: {error}") from error


def _shrink(root: Path, config: Config, findings: list[Finding], held: baseline.Counts) -> list[str]:
    """Lower the baseline file. A group that grew stays as it was, so the next check still fails on it."""
    real = baseline.count(findings)
    lower = {key: min(limit, real[key]) for key, limit in held.items() if key in real}
    # @PersistentWrite: the baseline is a tracked file that a person asked to lower
    (root / config.baseline).write_text(baseline.render(lower), encoding=UTF8)
    return baseline.compare(findings, lower, config.never_baselined)


def against(root: Path, config: Config, revision: str) -> list[str]:
    """The lines of the baseline that rose since a revision. A revision that does not resolve is an error."""

    def git(*words: str) -> subprocess.CompletedProcess[str]:
        command = ["git", "-c", f"safe.directory={root}", "-C", str(root), *words]
        return subprocess.run(command, capture_output=True, text=True, check=False)

    if git("rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}").returncode:
        raise GuardError(f"git knows no commit {revision}")
    shown = git("show", f"{revision}:{config.baseline}")
    # The first commit with a baseline has none to compare with.
    return baseline.growth(_held(root, config), baseline.parse(shown.stdout)) if not shown.returncode else []


def _check_lines(root: Path, options: argparse.Namespace) -> list[str]:
    config = load(root)
    if options.against:
        return against(root, config, options.against)
    findings = check(read_tree(root, config), config)
    if options.ruff:
        findings += ruff.parse(options.ruff.read_text(encoding=UTF8), root)
    if options.baseline:
        counts = baseline.count(one for one in findings if not baseline.is_never(one.rule, config.never_baselined))
        sys.stdout.write(baseline.render(counts))
        return []
    held = _held(root, config)
    if not options.ruff:
        held = {key: limit for key, limit in held.items() if not key[0].startswith(ruff.PREFIX)}
    if options.shrink:
        if not options.ruff:
            raise GuardError("--shrink needs --ruff, or it would drop the debt of ruff")
        return _shrink(root, config, findings, held)
    return baseline.compare(findings, held, config.never_baselined)


def main(argv: list[str] | None = None) -> int:
    """Run the guard on the repository in the current folder."""
    options = _parser().parse_args(argv)
    if options.digest:
        sys.stdout.write(boundary.digest(options.digest) + "\n")
        return 0
    try:
        lines = _check_lines(Path.cwd(), options)
    except (GuardError, OSError) as error:
        sys.stderr.write(f"self_guard: {error}\n")
        return 2
    if not options.baseline:
        lines.append(f"self_guard: {len(lines)} findings")
        sys.stdout.write("\n".join(lines) + "\n")
        return int(len(lines) > 1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
