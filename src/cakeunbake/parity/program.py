"""The witness that is a program of the port, in any language.

It gets its arguments from the case file and prints one JSON object: the schema, and under `facts` a number, a text, a
list of numbers or a picture for each name. A picture holds its width, its height and its RGBA8 rows as hex digits. The
core adds the digest of each input file it was given, so a program names no evidence.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import override

from cakeunbake import host
from cakeunbake.parity.contract import ParityError, Picture, Statement, Value, Witness
from cakeunbake.parity.settings import Settings

SCHEMA = "cakeunbake.witness/1"
PICTURE = {"width", "height", "rgba"}
_INPUT = re.compile(r"\{([a-z0-9_]+)\}")


def digest(path: Path) -> str:
    """The SHA-256 of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _value(name: str, value: object) -> Value:
    if isinstance(value, (int, float, str)) and not isinstance(value, bool):
        return value
    if isinstance(value, list) and value and all(map(_is_number, value)):
        return tuple(float(n) for n in value)
    if isinstance(value, dict) and set(value) == PICTURE:
        try:
            return Picture(int(value["width"]), int(value["height"]), bytes.fromhex(str(value["rgba"])))
        except (TypeError, ValueError) as error:
            raise ParityError(f"the program answers {name} with a broken picture: {error}") from error
    raise ParityError(f"the program answers {name} with no number, text, list of numbers or picture")


def read_facts(printed: str) -> dict[str, Value]:
    """The facts of what a program printed."""
    try:
        document = json.loads(printed)
    except json.JSONDecodeError as error:
        raise ParityError(f"the program printed no JSON: {error}") from error
    if not isinstance(document, dict) or document.get("schema") != SCHEMA or set(document) != {"schema", "facts"}:
        raise ParityError(f"the program printed no {SCHEMA} with its facts alone")
    facts = document["facts"]
    if not isinstance(facts, dict) or not facts:
        raise ParityError("the program printed no fact")
    return {name: _value(name, value) for name, value in facts.items()}


class Program(Witness):
    """Runs the program that `run` of its table names, where `{name}` is the path of an input."""

    name = "program"

    @override
    def testify(self, own: Settings, shared: Settings, inputs: Mapping[str, Path]) -> Statement:
        words = own.texts("run")
        used = sorted({name for word in words for name in _INPUT.findall(word)})
        unknown = [name for name in used if name not in inputs]
        if unknown:
            raise ParityError(f"{own.where} names no input of the case: {', '.join(unknown)}")
        argv = [_INPUT.sub(lambda found: str(inputs[found.group(1)].resolve()), word) for word in words]
        facts = read_facts(host.run(argv).stdout)
        return Statement({name: digest(inputs[name]) for name in used if inputs[name].is_file()}, facts)
