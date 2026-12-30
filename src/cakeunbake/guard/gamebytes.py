"""The content of one tracked file that is game bytes, whatever its name says.

- hygiene.generated-folder: no file is tracked in a folder that holds a dump, generated assembly or a build.
- hygiene.large-file: no tracked file is over 2 MiB.
- hygiene.binary-content: no file holds binary content, except a PNG under `docs/`.
- hygiene.data-dump: no file is assembly generated from a dump, a long run of data lines, or C source that spells
  game data as hex words.
"""

from __future__ import annotations

import re

from cakeunbake.guard.finding import Finding

GAME_FOLDERS = ("asm/", "roms/", "build/", "assets/", "toolchain/", "extracted/", ".cakeunbake/")
MAX_BYTES = 2 * 1024 * 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MARKER = b"Generated from the owner's " + b"dump by"
C_SUFFIXES = (".c", ".h")
DATA_LINE = re.compile(rb"^\s*\.(word|byte|4byte|half|2byte|quad|long)\b")
DATA_RUN = 64
ASM_HEX_LINE = re.compile(
    rb'^\s*"(?:\\t|\s)*\.(?:word|byte|4byte|half|2byte|quad|long)(?:\\t|\s)+(?:0x[0-9a-fA-F]+(?:,|\\t|\\n|"|\s)*)+$'
)
ASM_HEX_RUN = 16
HEX_WORD_LINE = re.compile(rb"^\s*(?:0x[0-9a-fA-F]{4,8}\s*,\s*){5,}")
HEX_LINE_RUN = 4
SECTION_HEX_ARRAY = re.compile(rb"__attribute__\s*\(\s*\(\s*section\s*\([^)]+\)\s*\)\s*\)\s*=\s*\{([^{}]*)\}", re.S)
HEX_WORD = re.compile(rb"\b0x[0-9a-fA-F]{8}\b")
SECTION_WORDS = 12
BINARY_RULE = "hygiene.binary-content"
HEX_DUMP = "a raw hex word array dump in C source"


def _runs(data: bytes, c_source: bool) -> str | None:
    """What a run of lines says about the file, or None."""
    limits = [(DATA_LINE, DATA_RUN, f"a run of {DATA_RUN} data lines, which is assembly of game data")]
    if c_source:
        limits.append((ASM_HEX_LINE, ASM_HEX_RUN, f"a run of {ASM_HEX_RUN} inline asm hex data lines in C source"))
        limits.append((HEX_WORD_LINE, HEX_LINE_RUN, HEX_DUMP))
    counts = [0] * len(limits)
    for line in data.split(b"\n"):
        for index, (pattern, limit, what) in enumerate(limits):
            counts[index] = counts[index] + 1 if pattern.match(line) else 0
            if counts[index] >= limit:
                return what
    return None


def _data_dump(rel: str, data: bytes) -> str | None:
    c_source = rel.lower().endswith(C_SUFFIXES)
    if MARKER in data:
        return "assembly generated from a dump"
    found = _runs(data, c_source)
    if found or not c_source:
        return found
    pinned = (len(HEX_WORD.findall(match.group(1))) for match in SECTION_HEX_ARRAY.finditer(data))
    return HEX_DUMP if any(count >= SECTION_WORDS for count in pinned) else None


def content_findings(rel: str, data: bytes) -> list[Finding]:
    """The rules over the path and bytes of one tracked file.

    @param rel the path below the repository root, with forward slashes
    @param data every byte of the file
    @return one finding per broken rule
    """
    out: list[Finding] = []
    if rel.startswith(GAME_FOLDERS):
        out.append(Finding("hygiene.generated-folder", rel, "a dump, generated or build folder is never tracked"))
    if len(data) > MAX_BYTES:
        out.append(Finding("hygiene.large-file", rel, f"a file of {len(data)} bytes is over the 2 MiB bound"))
        return out
    if rel.startswith("docs/") and rel.lower().endswith(".png") and data.startswith(PNG_MAGIC):
        return out
    if b"\0" in data:
        out.append(Finding(BINARY_RULE, rel, "binary content is never tracked"))
        return out
    dump = _data_dump(rel, data)
    if dump:
        out.append(Finding("hygiene.data-dump", rel, dump))
    return out
