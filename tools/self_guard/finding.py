"""One finding of the guard: the rule that broke, the place, what is wrong and how much of it there is."""

from __future__ import annotations

from dataclasses import dataclass


class GuardError(Exception):
    """A config, a baseline, a report or a source file the guard cannot use."""


@dataclass(frozen=True, order=True)
class Finding:
    """A broken rule. `amount` is what the baseline counts: 1, or how far a measure lies over its limit."""

    path: str
    line: int
    rule: str
    message: str
    amount: int = 1

    def text(self) -> str:
        """The line a person reads."""
        return f"{self.path}:{self.line}: {self.rule}: {self.message}"
