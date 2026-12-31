"""Write `build/<v>/blobs-decoded.json` from a table of decoded blob rows.

The table is a TOML file with `schema = 1` and one `[blob.<name>]` table per row. A row is decoded when its `state` is
`decoded`. It names a `type`, says `exact = true` when an encoder writes the same bytes again from the decoded content
and `exact = false` when only a decoder or a token replay accepted them, and names, under `rom.<version>`, one or more
`[start, end]` ranges by file offset. Every decoded row of the version must name at least one range and each range must
lie inside the dump. The dump must hash to the hash of record. Anything else stops the run with the row named: nothing
is clamped and nothing is skipped. Rows that are only observed are not written, and container rows may overlap the rows
decoded from them.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

from cakeunbake.phase1.spans import merge, subtract
from cakeunbake.phase1.weighted import Decoded
from cakeunbake.plugin import ConsolePlugin
from cakeunbake.program import Program
from cakeunbake.project import Project, ProjectError, Version

SCHEMA = 1


def _offset(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProjectError(f"{where} must be an integer ROM byte offset, got {value!r}")
    return value


def _entry(item: Any, where: str) -> tuple[int, int, str, str, bool]:
    if not isinstance(item, dict):
        raise ProjectError(f"{where} must be an object")
    missing = [k for k in ("start", "end", "name", "kind", "exact") if k not in item]
    if missing:
        raise ProjectError(f"{where} lacks {', '.join(missing)}")
    start, end = _offset(item["start"], where), _offset(item["end"], where)
    name, kind, exact = item["name"], item["kind"], item["exact"]
    if not isinstance(name, str) or not name or not isinstance(kind, str) or not kind:
        raise ProjectError(f"{where} needs a non empty name and kind")
    if not isinstance(exact, bool):
        raise ProjectError(f"{where} needs exact true or false")
    if end < start:
        raise ProjectError(f"{where} ends before it starts")
    return start, end, name, kind, exact


def _joined(entries: list[list[Any]]) -> list[list[Any]]:
    """The entries in ROM order, neighbours of one name and kind joined."""
    out: list[list[Any]] = []
    for e in sorted(entries, key=lambda e: (e[1], e[0])):
        last = out[-1] if out else None
        if last and last[0] == e[0] and last[3] == e[3] and last[1] + last[2] == e[1]:
            last[2] += e[2]
        else:
            out.append(e)
    return out


def read_decoded(path: Path, head: int, rom_size: int, taken: list[tuple[int, int]]) -> Decoded:
    """The decoded blob entries of `blobs-decoded.json`, or none when the file is absent.

    Each entry is an object with `start`, `end`, `name`, `kind` and `exact`, by ROM byte offset. Every span is clamped
    to [head, rom_size], cut by the merged `taken` ranges (code and data) and by the spans claimed before it, exact
    entries first, so no decoded byte overlaps another region or counts twice.
    """
    if not path.is_file():
        return Decoded([], [])
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ProjectError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, list):
        raise ProjectError(f"{path} must be a JSON list of objects")
    entries = [_entry(item, f"{path} entry {i}") for i, item in enumerate(raw)]
    out: dict[bool, list[list[Any]]] = {True: [], False: []}
    claimed = list(taken)
    for start, end, name, kind, exact in sorted(entries, key=lambda e: not e[4]):
        pieces = subtract(merge([(start, min(end, rom_size))], head), claimed)
        out[exact].extend([name, a, b - a, kind] for a, b in pieces)
        claimed = merge([*claimed, *pieces])
    return Decoded(_joined(out[True]), _joined(out[False]))


def program_blobs(
    project: Project, version: Version, program: Program, head: int, taken: list[tuple[int, int]]
) -> Decoded:
    """The decoded blobs inside the program. A disc project names them by file, which `phase1/discpart.py` reads."""
    if project.disc is not None:
        return Decoded([], [])
    path = project.build / version.name / "blobs-decoded.json"
    if project.blobs_declared and not path.is_file():
        raise ProjectError(
            f"{path} is not there: this project declares blob decoding, run its blob decoders "
            "(make blobs-decoded) before cakeunbake report"
        )
    return read_decoded(path, head, len(program.data), taken)


def decoded_spans(table: dict[str, Any], version: str, size: int, where: Path) -> list[tuple[int, int, str, str, bool]]:
    """The decoded spans of one version as (start, end, name, kind, exact), in file order."""
    if table.get("schema") != SCHEMA:
        raise ProjectError(f"{where} has an unknown schema: expected {SCHEMA}")
    spans: list[tuple[int, int, str, str, bool]] = []
    for name, row in table.get("blob", {}).items():
        if row.get("state") != "decoded":
            continue
        ranges = row.get("rom", {}).get(version)
        if ranges is None:
            continue
        if not row.get("type"):
            raise ProjectError(f"{where}: row {name} has no type")
        if not ranges:
            raise ProjectError(f"{where}: row {name} names no range for {version}")
        if not isinstance(row.get("exact"), bool):
            raise ProjectError(f"{where}: row {name} says no exact = true or false")
        for pair in ranges:
            if len(pair) != 2 or not 0 <= pair[0] < pair[1] <= size:
                raise ProjectError(f"{where}: row {name} has range {pair!r} outside the {size} byte dump")
            spans.append((pair[0], pair[1], name, row["type"], row["exact"]))
    spans.sort(key=lambda s: (s[0], -s[1], s[2]))
    return spans


# @PersistentWrite: the report reads the decoded blobs
def write_decoded(project: Project, plugin: ConsolePlugin, version: Version, table_path: Path) -> str:
    """Write the decoded spans of one version beside its build tables and say what they cover."""
    if not version.dump.is_file():
        raise ProjectError(f"version {version.name}: the dump {version.dump} is not there")
    data = version.dump.read_bytes()
    if version.hash and plugin.digest(data) != version.hash:
        raise ProjectError(f"{version.dump} does not hash to the hash of record")
    if not table_path.is_file():
        raise ProjectError(f"{table_path} is not there")
    table = tomllib.loads(table_path.read_text(encoding="utf-8"))
    spans = decoded_spans(table, version.name, len(data), table_path)
    out = [{"start": s, "end": e, "name": n, "kind": k, "exact": x} for s, e, n, k, x in spans]
    target = project.build / version.name / "blobs-decoded.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(out, indent=0) + "\n", encoding="utf-8")
    covered = 0
    end = 0
    for s, e, *_ in spans:
        covered += max(0, e - max(s, end))
        end = max(end, e)
    return f"decoded {version.name}: {len(out)} decoded spans, {covered} distinct bytes"
