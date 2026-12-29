"""The config, the shrinking baseline, the command and the processor time gate of the self guard."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fake_git import git, repositories  # noqa: F401
from guard_tree import CONFIG

from self_guard import __main__ as command
from self_guard import baseline, config, cpu_gate, ruff
from self_guard.finding import Finding, GuardError

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = """
baseline = "guard.baseline"
never_baselined = ["graph.*"]
module = [{ name = "all", files = ["*.py"] }]
[paths]
source = ["core/*.py"]
tests = ["tests/*.py"]
text = ["bin/*"]
docs = ["*.md"]
manifests = ["pyproject.toml"]
[limits]
function_lines = 60
function_statements = 40
cyclomatic = 12
cognitive = 15
nesting = 4
parameters = 5
duplicate_tokens = 40
literal_length = 4
literal_repeats = 2
boolean_operators = 2
ternaries = 1
source_lines = 400
test_lines = 500
doc_lines = 150
test_cpu_ms = 100
[words]
markers = ["LATER"]
errors = ["whoops"]
message_calls = ["Finding"]
game_names = []
game_features = []
[effects]
env_allow = []
socket_modules = ["socket"]
[graph]
core = "core"
plugins = []
tools = []
"""
FILES = {
    config.CONFIG: SETTINGS,
    "guard.baseline": baseline.HEADER,
    "core/__init__.py": "def f(a):\n    return a + 7 + 8\n",
    "tests/test_a.py": "def test_a():\n    assert True\n",
    "bin/run": "true\n",
    "README.md": "# Title\n",
    "pyproject.toml": '[project]\nname = "core"\ndependencies = []\n',
}
DEBT = "clean.magic-number core/__init__.py"


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A small repository with two numbers that have no name. The guard runs in it."""
    for name, text in FILES.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def hold(root: Path, *lines: str) -> None:
    (root / "guard.baseline").write_text(baseline.HEADER + "".join(f"{line}\n" for line in lines))


def report(root: Path, *codes: str) -> str:
    rows = [
        {"filename": str(root / "core" / "a.py"), "code": code, "message": "m", "location": {"row": 3}}
        for code in codes
    ]
    path = root / "ruff.json"
    path.write_text(json.dumps(rows))
    return str(path)


def test_the_tracked_config_and_baseline_read() -> None:
    real = config.load(ROOT)
    held = baseline.parse((ROOT / real.baseline).read_text(encoding="utf-8"))
    assert not [rule for rule, _ in held if baseline.is_never(rule, real.never_baselined)]
    assert real.limits.test_cpu_ms == 100


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("nesting = 4\n", "", "limits has no key nesting"),
        ("nesting = 4", "nesting = 4\nnests = 4", "limits has the unknown key nests"),
        ("nesting = 4", 'nesting = "4"', "limits.nesting is not of type int"),
        ("nesting = 4", "nesting = true", "limits.nesting is not of type int"),
        ("nesting = 4", "nesting = 0", "limits.nesting is empty"),
        ('text = ["bin/*"]', 'text = "bin/*"', "paths.text is not a list of strings"),
        ('{ name = "all", files = ["*.py"] }', '{ name = "all" }', "module 1 has no key files"),
        ("[graph]", "[graph", "tools/self_guard.toml:"),
    ],
)
def test_a_config_with_a_fault_is_refused(old: str, new: str, message: str) -> None:
    with pytest.raises(GuardError, match=message):
        config.parse(SETTINGS.replace(old, new))


def test_a_pattern_that_names_no_file_is_refused(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tree / "bin" / "run").unlink()
    assert command.main([]) == 2
    assert "the pattern bin/* names no file" in capsys.readouterr().err


@pytest.mark.parametrize("text", ["a b\n", "a b 0\n", "a b 01\n", "a b -1\n", "b x 1\na x 1\n", "a b 1\na b 2\n"])
def test_a_baseline_with_a_fault_is_refused(text: str) -> None:
    with pytest.raises(GuardError, match="baseline"):
        baseline.parse(text)


def test_a_baseline_reads_back_what_it_wrote() -> None:
    counts = {("b.x", "p"): 3, ("a.x", "q"): 1}
    assert baseline.parse(baseline.render(counts)) == counts


def test_the_baseline_fails_on_growth_and_on_a_line_that_is_too_high() -> None:
    findings = [Finding("p", 4, "a.x", "m", 2), Finding("p", 5, "a.x", "m", 1)]
    assert baseline.compare(findings, {("a.x", "p"): 3}, ()) == []
    assert baseline.compare(findings, {("a.x", "p"): 2}, ()) == [
        "p:4: a.x: m (3 over a baseline of 2)",
        "p:5: a.x: m (3 over a baseline of 2)",
    ]
    assert baseline.compare(findings, {("a.x", "p"): 4}, ()) == ["baseline: a.x p holds 4 but the tree has 3, lower it"]
    assert baseline.compare([], {("a.x", "p"): 4}, ()) == ["baseline: a.x p holds 4 but the tree has 0, lower it"]


def test_a_rule_that_is_never_baselined_takes_no_line() -> None:
    findings = [Finding("p", 1, "graph.cycle", "m")]
    lines = baseline.compare(findings, {("graph.cycle", "p"): 1}, CONFIG.never_baselined)
    assert lines == ["baseline: graph.cycle takes no baseline line, remove the one of p", "p:1: graph.cycle: m"]


def test_only_a_new_rule_may_add_lines_to_an_older_baseline() -> None:
    old = {("a.x", "p"): 2, ("a.x", "q"): 2}
    new = {("a.x", "p"): 1, ("a.x", "q"): 3, ("a.x", "r"): 1, ("b.x", "p"): 9}
    assert baseline.growth(new, old) == ["baseline: a.x q rose from 2 to 3", "baseline: a.x r rose from 0 to 1"]


def test_the_command_holds_the_tree_to_its_baseline(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert command.main([]) == 1
    assert "core/__init__.py:2: clean.magic-number: 7 has no name" in capsys.readouterr().out
    hold(tree, f"{DEBT} 2")
    assert command.main([]) == 0
    assert capsys.readouterr().out == "self_guard: 0 findings\n"


def test_the_command_prints_the_baseline_of_the_tree(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert command.main(["--baseline"]) == 0
    assert capsys.readouterr().out == f"{baseline.HEADER}{DEBT} 2\n"
    assert (tree / "guard.baseline").read_text() == baseline.HEADER


def test_shrink_lowers_a_line_and_never_raises_one(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    empty = report(tree)
    hold(tree, "clean.gone core/a.py 4", f"{DEBT} 5")
    assert command.main(["--ruff", empty, "--shrink"]) == 0
    assert (tree / "guard.baseline").read_text() == f"{baseline.HEADER}{DEBT} 2\n"
    hold(tree, f"{DEBT} 1")
    assert command.main(["--ruff", empty, "--shrink"]) == 1
    assert (tree / "guard.baseline").read_text() == f"{baseline.HEADER}{DEBT} 1\n"
    assert "2 over a baseline of 1" in capsys.readouterr().out
    assert command.main(["--shrink"]) == 2


def test_the_findings_of_ruff_share_the_baseline(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    hold(tree, f"{DEBT} 2", "ruff.C901 core/a.py 1")
    assert command.main(["--ruff", report(tree, "C901")]) == 0
    assert command.main([]) == 0
    assert command.main(["--ruff", report(tree, "C901", "C901")]) == 1
    assert "core/a.py:3: ruff.C901: m (2 over a baseline of 1)" in capsys.readouterr().out
    assert command.main(["--ruff", report(tree)]) == 1


def test_a_ruff_report_that_does_not_read_is_refused(tmp_path: Path) -> None:
    for text in ("", "{", '[{"code": "E1"}]', "[1]"):
        with pytest.raises(GuardError, match="the ruff report does not read"):
            ruff.parse(text, tmp_path)


@pytest.mark.usefixtures("repositories")
def test_against_refuses_a_baseline_that_rose_since_a_commit(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    git(tree, "init")
    (tree / "guard.baseline").unlink()
    git(tree, "add", ".")
    git(tree, "commit", "-m", "none")
    hold(tree, f"{DEBT} 2")
    assert command.main(["--against", "HEAD"]) == 0
    git(tree, "add", ".")
    git(tree, "commit", "-m", "held")
    assert command.main(["--against", "HEAD"]) == 0
    hold(tree, f"{DEBT} 3")
    assert command.main(["--against", "HEAD"]) == 1
    assert "rose from 2 to 3" in capsys.readouterr().out
    assert command.main(["--against", "nowhere"]) == 2


def test_the_command_prints_the_digest_of_a_word(capsys: pytest.CaptureFixture[str]) -> None:
    assert command.main(["--digest", "Toy Racer"]) == 0
    assert capsys.readouterr().out.strip() == CONFIG.words.game_names[0]


def drive(times: list[float], budget: int = 100) -> tuple[cpu_gate.CpuGate, int]:
    """Send one test through the gate. Each run of it takes the next of `times`."""
    clock = 0.0
    runs = iter(times)

    def spend(*_: object) -> None:
        nonlocal clock
        clock += next(runs)

    rerun = cast("Callable[[pytest.Item, pytest.Item | None], None]", spend)
    gate = cpu_gate.CpuGate(budget, clock=lambda: clock, rerun=rerun)
    item = cast("pytest.Item", SimpleNamespace(nodeid="tests/test_a.py::test_a"))
    protocol = gate.pytest_runtest_protocol(item, None)
    next(protocol)
    spend()
    with pytest.raises(StopIteration) as stop:
        protocol.send(True)
    assert stop.value.value is True
    return gate, len(times) - len(list(runs))


@pytest.mark.parametrize(
    ("times", "runs", "over"), [([99], 1, []), ([400, 60], 2, []), ([400, 300, 90], 3, []), ([400, 200, 300], 3, [200])]
)
def test_the_gate_counts_the_least_time_of_three_runs(times: list[float], runs: int, over: list[float]) -> None:
    gate, used = drive(times)
    assert used == runs
    assert [one.spent for one in gate.over] == over


@pytest.mark.parametrize(("time", "before", "after"), [(50, 0, 0), (500, 0, 1), (500, 2, 2)])
def test_the_gate_turns_a_green_run_red(time: float, before: int, after: int) -> None:
    gate, _ = drive([time, time, time])
    session = cast("pytest.Session", SimpleNamespace(exitstatus=before))
    gate.pytest_sessionfinish(session, before)
    assert session.exitstatus == after
    lines: list[str] = []
    gate.pytest_terminal_summary(cast("pytest.TerminalReporter", SimpleNamespace(write_line=lines.append)))
    named = ["test.cpu-time: tests/test_a.py::test_a took 500 ms of at most 100 ms"]
    assert lines == (named if time > gate.budget_ms else [])


def test_the_gate_runs_in_this_suite_with_the_tracked_budget(request: pytest.FixtureRequest) -> None:
    gate = request.config.pluginmanager.get_plugin("self_guard_cpu_gate")
    assert isinstance(gate, cpu_gate.CpuGate)
    assert gate.budget_ms == config.load(ROOT).limits.test_cpu_ms


def test_processor_time_only_rises() -> None:
    first = cpu_gate.processor_ms()
    sum(range(10000))
    assert cpu_gate.processor_ms() > first
