"""The report of a verdict. The same verdict gives the same bytes: no clock, no path and no order of arrival."""

from __future__ import annotations

import hashlib
import json
import re
import struct
import zlib
from pathlib import Path

from cakeunbake.parity.compare import Finding, Judged, Verdict
from cakeunbake.parity.contract import CHANNELS, ParityError, Picture, Value

SCHEMA = "cakeunbake.parity/1"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
PNG_RGBA8 = (8, 6, 0, 0, 0)
BEST = 9


def _plain(value: Value) -> object:
    if isinstance(value, Picture):
        digest = hashlib.sha256(value.rgba).hexdigest()
        return {"width": value.width, "height": value.height, "sha256": digest}
    return list(value) if isinstance(value, tuple) else value


def _finding(found: Finding) -> dict[str, str]:
    return {"kind": found.kind, "fact": found.fact, "witness": found.role, "text": found.text}


def _fact(judged: Judged) -> dict[str, object]:
    return {
        "fact": judged.fact,
        "unit": judged.rule.unit,
        "tolerance": judged.rule.tolerance,
        "waiver": judged.rule.waiver,
        "answers": {str(role): _plain(value) for role, value in judged.answers.items()},
        "match": not judged.findings,
    }


def as_json(verdict: Verdict) -> str:
    """The verdict for a program."""
    document = {
        "schema": SCHEMA,
        "case": verdict.case,
        "match": verdict.match,
        "evidence": {str(role): evidence for role, evidence in verdict.evidence.items()},
        "facts": [_fact(judged) for judged in verdict.judged],
        "findings": [_finding(found) for found in verdict.findings],
    }
    return json.dumps(document, indent=2, sort_keys=True, allow_nan=False) + "\n"


def lines(verdict: Verdict) -> list[str]:
    """The verdict for a reader: what was looked at, what was not asked for, and each finding."""
    good = sum(not judged.findings for judged in verdict.judged)
    out = [f"parity {verdict.case}: {verdict.title}"]
    for role, evidence in verdict.evidence.items():
        out.append(f"  {role}: " + ", ".join(f"{name} {evidence[name]}" for name in sorted(evidence)))
    waivers = {judged.rule.prefix: judged.rule.waiver for judged in verdict.judged if judged.rule.waiver}
    out += [f"  waived for {prefix}: {waivers[prefix]}" for prefix in sorted(waivers)]
    out += [f"  {f.kind}: {f.fact} {f.role} {f.text}".replace("  ", " ") for f in verdict.findings]
    word = "MATCH" if verdict.match else "MISMATCH"
    out.append(f"{word}: {good} of {len(verdict.judged)} facts agree, {len(verdict.findings)} findings")
    return out


def png(picture: Picture) -> bytes:
    """A PNG file of the pixels."""

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

    stride = picture.width * CHANNELS
    rows = b"".join(b"\0" + picture.rgba[y * stride : (y + 1) * stride] for y in range(picture.height))
    head = struct.pack(">IIBBBBB", picture.width, picture.height, *PNG_RGBA8)
    return PNG_MAGIC + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows, BEST)) + chunk(b"IEND", b"")


# @PersistentWrite: the report is what the run is for, in a folder the caller names
def write(verdict: Verdict, out: Path) -> None:
    """Write parity.json, parity.txt and each witness's picture of a fact that fails.

    A folder that already holds something is refused, for a picture left from an older run would lie.
    """
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise ParityError(f"the report folder is not empty: {out}")
    (out / "parity.json").write_text(as_json(verdict), encoding="utf-8")
    (out / "parity.txt").write_text("\n".join(lines(verdict)) + "\n", encoding="utf-8")
    for judged in verdict.judged:
        for role, value in judged.answers.items() if judged.findings else ():
            if isinstance(value, Picture):
                name = re.sub(r"[^A-Za-z0-9._-]", "_", judged.fact)
                (out / f"{name}.{role}.png").write_bytes(png(value))
