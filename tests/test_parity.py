"""The parity check on a made up case: what matches, each way to fail, the report and the command."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping
from pathlib import Path
from typing import override

import pytest
from fakes import FakeEntry

from cakeunbake.cli import main
from cakeunbake.parity import contract, report
from cakeunbake.parity.compare import Verdict, difference, judge
from cakeunbake.parity.contract import ParityCase, ParityError, Picture, Role, Rule, Statement, Value

RED = Picture(2, 1, bytes((255, 0, 0, 255, 250, 0, 0, 255)))
RULES = (
    Rule("lift.", "seconds", 0.1),
    Rule("wall.", "pixels", 4),
    Rule("name.", "text", roles=(Role.SOURCE, Role.PORT), waiver="the program never prints it"),
)
FACTS: dict[str, Value] = {"lift.time": 3.0, "lift.stop": (0.0, 5.5), "wall.1": RED, "name.1": "hall"}
Told = dict[Role, Statement]


@dataclasses.dataclass(frozen=True)
class ToyCase(ParityCase):
    told: Mapping[Role, Statement] = dataclasses.field(default_factory=dict)

    @override
    def testify(self, role: Role, inputs: Mapping[str, Path]) -> Statement:
        assert set(inputs) == {"rom"}
        return self.told[role]


def statements(**changed: Mapping[str, Value | None]) -> Told:
    """Three witnesses that agree, with the answers of some changed or, by None, taken away."""
    out: Told = {}
    for role in Role:
        facts: dict[str, Value | None] = dict(FACTS)
        if role is Role.REFERENCE:
            del facts["name.1"]
        facts.update(changed.get(role, {}))
        out[role] = Statement({"build": f"{role}-1"}, {k: v for k, v in facts.items() if v is not None})
    return out


def toy(told: Told, rules: tuple[Rule, ...] = RULES) -> ToyCase:
    return ToyCase("toy", "A toy lift", {"rom": "the program"}, rules, told)


def verdict(**changed: Mapping[str, Value | None]) -> Verdict:
    told = statements(**changed)
    return judge(toy(told), told)


def kinds(found: Verdict) -> list[tuple[str, str, str]]:
    return [(f.kind, f.fact, f.role) for f in found.findings]


def test_witnesses_that_agree_within_the_tolerance_match() -> None:
    near = Picture(2, 1, bytes((251, 0, 0, 255, 250, 4, 0, 255)))
    assert verdict().match
    assert verdict(reference={"lift.time": 3.05}, port={"wall.1": near}).match


@pytest.mark.parametrize(
    ("role", "facts", "expected"),
    [
        ("port", {"lift.time": 3.2}, ("mismatch", "lift.time", "port")),
        ("reference", {"lift.stop": (0.0, 6.0)}, ("mismatch", "lift.stop", "reference")),
        ("port", {"lift.stop": (0.0,)}, ("mismatch", "lift.stop", "port")),
        ("port", {"name.1": "attic"}, ("mismatch", "name.1", "port")),
        ("port", {"wall.1": "red"}, ("mismatch", "wall.1", "port")),
        ("port", {"wall.1": Picture(1, 2, RED.rgba)}, ("mismatch", "wall.1", "port")),
        ("reference", {"lift.time": None}, ("missing", "lift.time", "reference")),
        ("source", {"lift.time": None}, ("missing", "lift.time", "source")),
        ("reference", {"name.1": "hall"}, ("waived", "name.1", "reference")),
        ("port", {"door.1": 1}, ("unruled", "door.1", "")),
    ],
)
def test_each_gap_and_each_difference_fails(
    role: str, facts: dict[str, Value | None], expected: tuple[str, str, str]
) -> None:
    found = verdict(**{role: facts})
    assert not found.match
    assert kinds(found) == [expected]


def test_a_rule_with_no_fact_and_two_rules_for_one_fact_fail() -> None:
    told = statements()
    assert kinds(judge(toy(told, (*RULES, Rule("bridge.", "metres"))), told)) == [("idle", "bridge.", "")]
    twice = kinds(judge(toy(told, (*RULES, Rule("lift.time", "seconds"))), told))
    assert twice == [("unruled", "lift.time", ""), ("idle", "lift.time", "")]


def test_a_picture_says_how_many_pixels_differ_and_where() -> None:
    other = Picture(2, 1, bytes((255, 0, 0, 255, 200, 0, 0, 255)))
    assert difference(RED, other, 4) == "differs in 1 of 2 pixels by up to 50, first at x 1 y 0"
    assert difference(1, "1", 0) == "is of another kind or size"


@pytest.mark.parametrize(
    ("facts", "message"), [({"lift.time": float("nan")}, "not finite"), ({"lift.time": True}, "with a bool")]
)
def test_an_answer_that_is_no_value_is_refused(facts: dict[str, Value | None], message: str) -> None:
    with pytest.raises(ParityError, match=message):
        verdict(port=facts)


def test_a_case_that_cannot_prove_anything_is_refused() -> None:
    told = statements()
    with pytest.raises(ParityError, match="no rule of toy asks reference"):
        judge(toy(told, RULES[2:]), told)
    with pytest.raises(ParityError, match="needs a statement of each"):
        judge(toy(told), {Role.SOURCE: told[Role.SOURCE]})
    told[Role.REFERENCE] = Statement({}, told[Role.REFERENCE].facts)
    with pytest.raises(ParityError, match="the reference witness names no evidence"):
        judge(toy(told), told)


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda: Rule("", "m"), "needs a prefix"),
        (lambda: Rule("a", "m", -1), "tolerance"),
        (lambda: Rule("a", "m", roles=(Role.PORT, Role.PORT)), "two different witnesses"),
        (lambda: Rule("a", "m", roles=(Role.SOURCE, Role.PORT)), "needs a waiver"),
        (lambda: Rule("a", "m", waiver="none needed"), "needs a waiver"),
        (lambda: Picture(2, 2, b"1234"), "holds 4 bytes"),
    ],
)
def test_a_broken_rule_or_picture_is_refused(make: object, message: str) -> None:
    assert callable(make)
    with pytest.raises(ParityError, match=message):
        make()


def test_the_report_is_the_same_whatever_the_order_of_the_answers(tmp_path: Path) -> None:
    told = statements(port={"wall.1": Picture(2, 1, bytes(8)), "lift.time": 9.0})
    turned = {r: Statement(t.evidence, dict(reversed(list(t.facts.items())))) for r, t in reversed(told.items())}
    for name, given in (("a", told), ("b", turned)):
        report.write(judge(toy(given), given), tmp_path / name)
    names = sorted(p.name for p in (tmp_path / "a").iterdir())
    pictures = ["wall.1.port.png", "wall.1.reference.png", "wall.1.source.png"]
    assert names == ["parity.json", "parity.txt", *pictures]
    assert all((tmp_path / "a" / n).read_bytes() == (tmp_path / "b" / n).read_bytes() for n in names)
    document = json.loads((tmp_path / "a" / "parity.json").read_text())
    assert (document["schema"], document["match"], len(document["findings"])) == ("cakeunbake.parity/1", False, 2)
    text = (tmp_path / "a" / "parity.txt").read_text()
    assert "waived for name.: the program never prints it" in text
    assert text.endswith("MISMATCH: 2 of 4 facts agree, 2 findings\n")
    with pytest.raises(ParityError, match="is not empty"):
        report.write(judge(toy(told), told), tmp_path / "a")


def install(monkeypatch: pytest.MonkeyPatch, *entries: FakeEntry) -> None:
    monkeypatch.setattr(contract, "entry_points", lambda group: list(entries))


def test_the_command_exits_by_the_verdict(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "rom").write_bytes(b"x")
    given = ["parity", "toy", "--input", f"rom={tmp_path / 'rom'}", "--out"]
    install(monkeypatch, FakeEntry("toy", toy(statements())))
    assert main(["parity"]) == 0
    assert capsys.readouterr().out == "toy: A toy lift\n"
    assert main([*given, str(tmp_path / "good")]) == 0
    install(monkeypatch, FakeEntry("toy", toy(statements(port={"lift.time": 4.0}))))
    assert main([*given, str(tmp_path / "bad")]) == 1
    assert "mismatch: lift.time port is 4.0 and not 3.0" in capsys.readouterr().out
    assert main(["parity", "toy"]) == 1
    assert "needs --out" in capsys.readouterr().err


def test_a_broken_entry_point_or_input_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    case = toy(statements())
    for entries, message in (
        ([FakeEntry("toy", object())], "is not a ParityCase"),
        ([FakeEntry("other", case)], "loads a case named toy"),
        ([FakeEntry("toy", case), FakeEntry("toy", case)], "claimed twice"),
        ([], "no parity case named toy: the installed cases are none"),
    ):
        install(monkeypatch, *entries)
        with pytest.raises(ParityError, match=message):
            contract.load("toy")
    for pairs, message in (
        (["disc=x"], "takes each of rom once"),
        ([f"rom={tmp_path / 'none'}"], "does not exist"),
        ([], "needs rom"),
    ):
        with pytest.raises(ParityError, match=message):
            contract.named_inputs(case, pairs)
