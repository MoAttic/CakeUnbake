"""The content of one tracked file that is game bytes, whatever its name says.

- hygiene.generated-folder: no file is tracked in a folder that holds a dump, generated assembly or a build.
- hygiene.large-file: no tracked file is over 2 MiB.
- hygiene.binary-content: no file holds binary content, except a PNG under `docs/`.
- hygiene.data-dump: no file is assembly generated from a dump, a long run of data lines, or C source that spells
  game data as hex words. The whole public SHA-256 round constant table is not game data.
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
# The 64 round constants of SHA-256 (FIPS 180-4, section 4.2.2), in their order.
SHA256_ROUND_WORDS = b"""
428a2f98 71374491 b5c0fbcf e9b5dba5 3956c25b 59f111f1 923f82a4 ab1c5ed5
d807aa98 12835b01 243185be 550c7dc3 72be5d74 80deb1fe 9bdc06a7 c19bf174
e49b69c1 efbe4786 0fc19dc6 240ca1cc 2de92c6f 4a7484aa 5cb0a9dc 76f988da
983e5152 a831c66d b00327c8 bf597fc7 c6e00bf3 d5a79147 06ca6351 14292967
27b70a85 2e1b2138 4d2c6dfc 53380d13 650a7354 766a0abb 81c2c92e 92722c85
a2bfe8a1 a81a664b c24b8b70 c76c51a3 d192e819 d6990624 f40e3585 106aa070
19a4c116 1e376c08 2748774c 34b0bcb5 391c0cb3 4ed8aa4a 5b9cca4f 682e6ff3
748f82ee 78a5636f 84c87814 8cc70208 90befffa a4506ceb bef9a3f7 c67178f2
""".split()
# The whole table on lines that hold nothing else, so a changed, partial or padded table still counts.
SHA256_TABLE = re.compile(
    rb"^[ \t]*" + rb"\s*,\s*".join(b"0x" + word for word in SHA256_ROUND_WORDS) + rb"(?:[ \t]*,)?[ \t\r]*\n",
    re.I | re.M,
)


def _runs(data: bytes, c_source: bool) -> str | None:
    """What a run of lines says about the file, or None."""
    limits = [(DATA_LINE, DATA_RUN, f"a run of {DATA_RUN} data lines, which is assembly of game data")]
    if c_source:
        # Taking out whole lines leaves the lines around the table adjacent, so they still count as one run.
        data = SHA256_TABLE.sub(b"", data)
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
