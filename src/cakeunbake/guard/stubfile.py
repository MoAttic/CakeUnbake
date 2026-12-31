"""structure.stub-file: every C, C++ and header file holds real code."""

from __future__ import annotations

import re

from cakeunbake.guard.source import strip

_SHELL_LINE = re.compile(r'^(?:#.*|[{}]\s*;?|extern\s*"\s*"\s*\{?)$')
_FUNCTION_MACRO = re.compile(r"^[ \t]*#[ \t]*define[ \t]+[A-Za-z_]\w*\(", re.M)


def stub_reason(text: str, header: bool) -> str:
    """Why a C, C++ or header file is a stub, or an empty string when it holds real code.

    Comments, strings, preprocessor lines and lone braces are not code. A file with fewer than two lines of code
    is a one line stub or a shell of includes and guards. A header that defines a function like macro holds code.
    """
    stripped = strip(text)
    if header and _FUNCTION_MACRO.search(stripped):
        return ""
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    code = [line for line in lines if not _SHELL_LINE.match(line)]
    if len(code) >= 2:
        return ""
    if not code:
        return "no code, only comments, includes, guards and braces"
    return "one line of code, a file holds more than a stub"
