"""The shrinking baseline: `rule path count` for each debt that predates its rule.

A group over its count fails, and so does a line above the real count, so a repair takes its line down with it. The
rules the config lists as never baselined take no line at all.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from fnmatch import fnmatch

from self_guard.finding import Finding, GuardError

type Counts = Mapping[tuple[str, str], int]
FIELDS = 3
HEADER = "# Old debt of the self guard: rule, path and amount. Lower a line when its debt shrinks. No line may grow.\n"


def parse(text: str) -> dict[tuple[str, str], int]:
    """The counts of a baseline text. Its lines are sorted, unique and above zero."""
    counts: dict[tuple[str, str], int] = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line or line.startswith("#"):
            continue
        words = line.split(" ")
        if len(words) != FIELDS or not words[-1].isdecimal() or words[-1].startswith("0"):
            raise GuardError(f"baseline line {number} is not `rule path count`: {line}")
        counts[words[0], words[1]] = int(words[-1])
    if render(counts).splitlines()[1:] != [line for line in text.splitlines() if line and not line.startswith("#")]:
        raise GuardError("the baseline is not sorted or holds a line twice")
    return counts


def render(counts: Counts) -> str:
    """The text of a baseline."""
    return HEADER + "".join(f"{rule} {path} {count}\n" for (rule, path), count in sorted(counts.items()))


def count(findings: Iterable[Finding]) -> dict[tuple[str, str], int]:
    """The summed amounts of the findings by rule and path."""
    counts: Counter[tuple[str, str]] = Counter()
    for finding in findings:
        counts[finding.rule, finding.path] += finding.amount
    return dict(counts)


def is_never(rule: str, never: Collection[str]) -> bool:
    """True when the config lets this rule hold no old debt."""
    return any(fnmatch(rule, pattern) for pattern in never)


def compare(findings: list[Finding], held: Counts, never: Collection[str]) -> list[str]:
    """The lines to print for every group that differs from the baseline. No line means the guard passes."""
    real = count(findings)
    out: list[str] = []
    for (rule, path), limit in sorted(held.items()):
        if is_never(rule, never):
            out.append(f"baseline: {rule} takes no baseline line, remove the one of {path}")
        elif real.get((rule, path), 0) < limit:
            out.append(f"baseline: {rule} {path} holds {limit} but the tree has {real.get((rule, path), 0)}, lower it")
    for finding in sorted(findings):
        limit = 0 if is_never(finding.rule, never) else held.get((finding.rule, finding.path), 0)
        total = real[finding.rule, finding.path]
        if total > limit:
            grown = f" ({total} over a baseline of {limit})" if limit else ""
            out.append(finding.text() + grown)
    return out


def growth(new: Counts, old: Counts) -> list[str]:
    """The lines that rose or appeared since an older baseline. A rule the older one never held may start its own."""
    known = {rule for rule, _ in old}
    return [
        f"baseline: {rule} {path} rose from {old.get((rule, path), 0)} to {count}"
        for (rule, path), count in sorted(new.items())
        if rule in known and count > old.get((rule, path), 0)
    ]
