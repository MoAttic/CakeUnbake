"""Case files, their settings, and witnesses that are programs, on a program that only the test knows."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import override

import pytest
from fakes import FakeEntry

from cakeunbake import host
from cakeunbake.cli import main
from cakeunbake.parity import casefile, contract
from cakeunbake.parity.contract import ParityError, Picture, Role, Statement, Witness
from cakeunbake.parity.program import read_facts
from cakeunbake.parity.settings import Settings

CASE = """
schema = "cakeunbake.case/1"
name = "toy"
title = "A toy lift"
[inputs]
rom = "the program"
[[rules]]
prefix = "lift."
unit = "seconds"
tolerance = 0.1
[[rules]]
prefix = "name."
unit = "text"
tolerance = 0
roles = ["source", "port"]
waiver = "the program never prints it"
[shared]
speed = 2
[witness.source]
use = "toy"
gives = 3.0
[witness.reference]
use = "toy"
gives = 3.05
[witness.port]
use = "program"
run = ["tell", "{rom}"]
"""


class Toy(Witness):
    name = "toy"

    @override
    def testify(self, own: Settings, shared: Settings, inputs: Mapping[str, Path]) -> Statement:
        assert (shared.whole("speed"), set(inputs)) == (2, {"rom"})
        named = {"name.1": "hall"} if own.where.endswith(Role.SOURCE) else {}
        return Statement({"build": own.where}, {"lift.1": own.number("gives"), **named})


@pytest.fixture
def tell(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, object]:
    """The facts that the program of the port prints, for the test to change."""
    facts: dict[str, object] = {"lift.1": 3, "name.1": "hall"}

    def execute(argv: Sequence[str], cwd: Path | None) -> host.Result:
        assert list(argv) == ["tell", str((tmp_path / "rom").resolve())]
        return host.Result(tuple(argv), 0, json.dumps({"schema": "cakeunbake.witness/1", "facts": facts}), "")

    monkeypatch.setattr(host, "execute", execute)
    monkeypatch.setattr(contract, "entry_points", lambda group: [FakeEntry("toy", Toy())])
    (tmp_path / "rom").write_bytes(b"x")
    return facts


def written(folder: Path, old: str = "", new: str = "") -> Path:
    assert old in CASE
    path = folder / "toy.toml"
    path.write_text(CASE.replace(old, new, 1) if old else CASE)
    return path


def run(folder: Path, out: str) -> int:
    case = written(folder) if not (folder / "toy.toml").exists() else folder / "toy.toml"
    return main(["parity", str(case), "--input", f"rom={folder / 'rom'}", "--out", str(folder / out)])


def test_the_command_exits_by_the_verdict(
    tell: dict[str, object], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(tmp_path, "good") == 0
    evidence = json.loads((tmp_path / "good" / "parity.json").read_text())["evidence"]
    assert evidence["port"] == {"rom": "2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881"}
    tell["lift.1"] = 4
    assert run(tmp_path, "bad") == 1
    assert "mismatch: lift.1 port is 4 and not 3.0" in capsys.readouterr().out
    assert run(tmp_path, "bad") == 1
    assert "is not empty" in capsys.readouterr().err


@pytest.mark.usefixtures("tell")
@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("gives = 3.0\n", "gives = 3.0\ngvies = 1\n", "toy.toml.witness.source holds gvies, which nothing reads"),
        ("speed = 2", "speed = 2\n[shared.more]\nx = 1", "toy.toml.shared holds more, which nothing reads"),
        ("gives = 3.0\n", 'gives = "3"\n', "gives is not a number"),
        ("gives = 3.0\n", "", "needs gives, a number"),
        ('use = "toy"', 'use = "ghost"', "uses no installed witness ghost: there are program, toy"),
        ("{rom}", "{disc}", "names no input of the case: disc"),
        ("cakeunbake.case/1", "cakeunbake.case/2", "has not the schema"),
        ('roles = ["source", "port"]', 'roles = ["source", "guess"]', "names no witness guess"),
        ("tolerance = 0.1", "tolerance = true", "tolerance is not a number"),
        ("[inputs]", "[inputs", "is no TOML"),
        ("[witness.port]", "[witness.prot]", "needs port, a table"),
    ],
)
def test_a_slip_in_a_case_file_is_refused(tmp_path: Path, old: str, new: str, message: str) -> None:
    path = written(tmp_path, old, new)
    with pytest.raises(ParityError, match=re.escape(message)):
        casefile.load(path).hear({"rom": tmp_path / "rom"})


@pytest.mark.parametrize(
    ("printed", "message"),
    [
        ("hello", "printed no JSON"),
        ("[]", "printed no cakeunbake.witness/1"),
        ('{"schema": "cakeunbake.witness/1", "facts": {}}', "printed no fact"),
        ('{"schema": "cakeunbake.witness/1", "facts": {"a": true}}', "answers a with no number"),
        ('{"schema": "cakeunbake.witness/1", "facts": {"a": []}}', "answers a with no number"),
        (
            '{"schema": "cakeunbake.witness/1", "facts": {"a": {"width": 1, "height": 1, "rgba": "ff"}}}',
            "holds 1 bytes",
        ),
        (
            '{"schema": "cakeunbake.witness/1", "facts": {"a": {"width": 1, "height": 1, "rgba": "x"}}}',
            "broken picture",
        ),
    ],
)
def test_a_program_that_prints_anything_else_is_refused(printed: str, message: str) -> None:
    with pytest.raises(ParityError, match=message):
        read_facts(printed)


def test_every_kind_of_fact_is_read() -> None:
    facts = {"a": 1.5, "b": "x", "c": [1, 2.5], "d": {"width": 1, "height": 1, "rgba": "01020304"}}
    found = read_facts(json.dumps({"schema": "cakeunbake.witness/1", "facts": facts}))
    assert found == {"a": 1.5, "b": "x", "c": (1.0, 2.5), "d": Picture(1, 1, bytes((1, 2, 3, 4)))}


def test_a_program_that_fails_stops_the_run(
    tell: dict[str, object], monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert tell
    monkeypatch.setattr(host, "execute", lambda argv, cwd: host.Result(tuple(argv), 1, "", "no arena"))
    assert run(tmp_path, "out") == 1
    assert "failed with 1: no arena" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_a_broken_entry_point_or_input_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for entries, message in (
        ([FakeEntry("toy", object())], "is not a Witness"),
        ([FakeEntry("other", Toy())], "loads a witness named toy"),
        ([FakeEntry("toy", Toy()), FakeEntry("toy", Toy())], "claimed twice"),
    ):
        monkeypatch.setattr(contract, "entry_points", lambda group, found=entries: found)
        with pytest.raises(ParityError, match=message):
            contract.registry()
    monkeypatch.setattr(contract, "entry_points", lambda group: [FakeEntry("toy", Toy())])
    case = casefile.load(written(tmp_path)).case
    for pairs, message in (
        (["disc=x"], "takes each of rom once"),
        ([f"rom={tmp_path / 'no'}"], "exist"),
        ([], "needs rom"),
    ):
        with pytest.raises(ParityError, match=message):
            contract.named_inputs(case, pairs)
