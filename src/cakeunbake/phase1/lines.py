"""The line of each function definition in a tracked source, which the map links to."""

from __future__ import annotations

import re
from pathlib import Path

from cakeunbake.guard.source import definitions, line_of, strip

# A signature that a conditional directive closes: each branch names one function and the body follows the #endif.
_BRANCH_SIGNATURE = re.compile(
    r"^[A-Za-z_][\w \t*]*?[ \t*]([A-Za-z_]\w*)[ \t]*\([^;{}#=]*\)[ \t]*\n(?=[ \t]*#[ \t]*(?:else|elif|endif)\b)", re.M
)


class Lines:
    """The definition lines of each source, read once per file. A function with no definition has line 0."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.files: dict[str, dict[str, int]] = {}

    def of(self, source: str, name: str) -> int:
        """The line that the definition of `name` starts on in `source`."""
        if source not in self.files:
            path = self.root / source
            code = strip(path.read_text(encoding="utf-8", errors="replace") if path.is_file() else "")
            found = {d.name: d.line for d in definitions(code) if d.body}
            for head in _BRANCH_SIGNATURE.finditer(code):
                found.setdefault(head[1], line_of(code, head.start(1)))
            self.files[source] = found
        return self.files[source].get(name, 0)
