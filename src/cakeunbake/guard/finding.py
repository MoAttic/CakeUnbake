"""One guard finding: the rule that broke, the place and what is wrong."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    message: str

    def text(self) -> str:
        return f"{self.path}: {self.rule}: {self.message}"
