"""Judge the statements of a case. Every gap is a finding: nothing passes because nobody looked."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from cakeunbake.parity.contract import CHANNELS, Case, ParityError, Picture, Role, Rule, Statement, Value


@dataclass(frozen=True)
class Finding:
    """One reason to fail: what kind, about which fact, by which witness, in words."""

    kind: str
    fact: str
    role: str
    text: str


@dataclass(frozen=True)
class Judged:
    """One fact with its rule and every answer."""

    fact: str
    rule: Rule
    answers: Mapping[Role, Value]
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class Verdict:
    """What a run found: every judged fact, and the findings that belong to no judged fact."""

    case: str
    title: str
    evidence: Mapping[Role, Mapping[str, str]]
    judged: tuple[Judged, ...]
    general: tuple[Finding, ...]

    @property
    def findings(self) -> tuple[Finding, ...]:
        """Every reason to fail."""
        return (*self.general, *(f for j in self.judged for f in j.findings))

    @property
    def match(self) -> bool:
        """True when nothing was found."""
        return not self.findings


def _numbers(value: Value) -> tuple[float, ...] | None:
    if isinstance(value, tuple):
        return value
    return (value,) if isinstance(value, (int, float)) else None


def _seen(picture: Picture) -> bytes:
    """The pixels as they show. The color of a clear pixel never does, so it counts as black."""
    out = bytearray(picture.rgba)
    for alpha in range(CHANNELS - 1, len(out), CHANNELS):
        if not out[alpha]:
            out[alpha - CHANNELS + 1 : alpha] = bytes(CHANNELS - 1)
    return bytes(out)


def _picture_difference(want: Picture, got: Picture, tolerance: float) -> str:
    if (want.width, want.height) != (got.width, got.height):
        return f"is {got.width}x{got.height} and not {want.width}x{want.height}"
    left, right = _seen(want), _seen(got)
    deltas = [abs(a - b) for a, b in zip(left, right, strict=True)]
    wrong = sorted({i // CHANNELS for i, delta in enumerate(deltas) if delta > tolerance})
    if not wrong:
        return ""
    y, x = divmod(wrong[0], want.width)
    total = want.width * want.height
    return f"differs in {len(wrong)} of {total} pixels by up to {max(deltas)}, first at x {x} y {y}"


def difference(want: Value, got: Value, tolerance: float) -> str:
    """Why two answers are not the same, or an empty string."""
    if isinstance(want, Picture) and isinstance(got, Picture):
        return _picture_difference(want, got, tolerance)
    if isinstance(want, str) and isinstance(got, str):
        return "" if want == got else f"is {got!r} and not {want!r}"
    left, right = _numbers(want), _numbers(got)
    if left is None or right is None or len(left) != len(right):
        return "is of another kind or size"
    worst = max((abs(a - b) for a, b in zip(left, right, strict=True)), default=0.0)
    return "" if worst <= tolerance else f"is {got} and not {want}, off by {worst:.6g}"


def _check_answers(role: Role, statement: Statement) -> None:
    if not statement.evidence or not all(statement.evidence.values()):
        raise ParityError(f"the {role} witness names no evidence")
    for fact, value in statement.facts.items():
        if isinstance(value, bool) or not isinstance(value, (int, float, str, tuple, Picture)):
            raise ParityError(f"the {role} witness answers {fact} with a {type(value).__name__}")
        if not all(math.isfinite(n) for n in _numbers(value) or ()):
            raise ParityError(f"the {role} witness answers {fact} with a number that is not finite")


def _judge(fact: str, rule: Rule, told: Mapping[Role, Statement]) -> Judged:
    answers = {role: told[role].facts[fact] for role in Role if fact in told[role].facts}
    findings = [Finding("missing", fact, role, "has no answer") for role in rule.roles if role not in answers]
    unasked = [role for role in answers if role not in rule.roles]
    findings += [Finding("waived", fact, role, "answers a fact that its rule lets it off") for role in unasked]
    if answers:
        first = next(iter(answers))
        for role in list(answers)[1:]:
            text = difference(answers[first], answers[role], rule.tolerance)
            if text:
                findings.append(Finding("mismatch", fact, role, f"{text}, as {first} says"))
    return Judged(fact, rule, answers, tuple(findings))


def _check_case(case: Case, told: Mapping[Role, Statement]) -> None:
    """Refuse a run that could match without all three witnesses."""
    if set(told) != set(Role):
        raise ParityError(f"{case.name} needs a statement of each of {', '.join(Role)}")
    uncalled = [role for role in Role if not any(role in rule.roles for rule in case.rules)]
    if uncalled:
        raise ParityError(f"no rule of {case.name} asks {', '.join(uncalled)}")
    for role, statement in told.items():
        _check_answers(role, statement)


def judge(case: Case, told: Mapping[Role, Statement]) -> Verdict:
    """Hold every answer to the rules of the case."""
    _check_case(case, told)
    judged, general = [], []
    used: set[str] = set()
    for fact in sorted({name for statement in told.values() for name in statement.facts}):
        rules = [rule for rule in case.rules if fact.startswith(rule.prefix)]
        if len(rules) != 1:
            general.append(Finding("unruled", fact, "", f"falls under {len(rules)} rules and not one"))
            continue
        used.add(rules[0].prefix)
        judged.append(_judge(fact, rules[0], told))
    idle = sorted({rule.prefix for rule in case.rules} - used)
    general += [Finding("idle", prefix, "", "is a rule that no fact falls under") for prefix in idle]
    evidence = {role: dict(told[role].evidence) for role in Role}
    return Verdict(case.name, case.title, evidence, tuple(judged), tuple(general))
