"""The findings of ruff, read from its JSON report, so that its old debt sits in the same shrinking baseline."""

from __future__ import annotations

import json
from pathlib import Path

from self_guard.finding import Finding, GuardError

PREFIX = "ruff."


def parse(text: str, root: Path) -> list[Finding]:
    """The findings of a report that `ruff check --output-format json` wrote for the tree at `root`."""
    try:
        return [
            Finding(
                Path(row["filename"]).relative_to(root).as_posix(),
                row["location"]["row"],
                PREFIX + (row["code"] or "syntax"),
                row["message"],
            )
            for row in json.loads(text)
        ]
    except (KeyError, TypeError, ValueError) as error:
        raise GuardError(f"the ruff report does not read: {type(error).__name__} {error}") from error
