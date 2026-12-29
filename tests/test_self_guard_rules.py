"""The import, boundary, effect, word and test rules of the self guard find violations and pass clean code."""

from __future__ import annotations

import dataclasses

import pytest
from guard_tree import CONFIG, one_test, page, python, sources

from self_guard import boundary, effects, graph, testrules, words
from self_guard.config import Module
from self_guard.finding import Finding, GuardError
from self_guard.source import Tree

LOW = "import os\nfrom pathlib import Path\n"
HIGH = "from core import low\n"


def found(findings: list[Finding]) -> list[tuple[str, int]]:
    return [(one.rule, one.line) for one in findings]


def test_a_clean_graph_passes() -> None:
    assert graph.check(sources(low=LOW, high=HIGH), CONFIG) == []


@pytest.mark.parametrize(
    "line", ["from core import high", "from core.high import a", "import core.high", "from . import high"]
)
def test_an_import_the_graph_does_not_list_fails(line: str) -> None:
    assert ("graph.module", 1) in found(graph.check(sources(low=line + "\n", high=HIGH), CONFIG))


def test_an_import_for_types_needs_only_a_types_entry() -> None:
    text = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from core import high\n"
    tree = sources(low=text, high=HIGH)
    assert ("graph.module", 3) in found(graph.check(tree, CONFIG))
    low, high = CONFIG.module
    typed = dataclasses.replace(CONFIG, module=(dataclasses.replace(low, types=("high",)), high))
    assert graph.check(tree, typed) == []


def test_an_edge_no_file_needs_fails() -> None:
    assert found(graph.check(sources(low=LOW, high=LOW), CONFIG)) == [("graph.unused-edge", 1)]


def test_a_file_in_no_module_fails() -> None:
    got = graph.check(sources(low=LOW, high=HIGH, stray=LOW), CONFIG)
    assert [(one.rule, one.path) for one in got] == [("graph.unclassified", "core/stray.py")]


def test_a_cycle_in_the_config_fails() -> None:
    looped = dataclasses.replace(CONFIG, module=(Module("a", ("a.py",), ("b",)), Module("b", ("b.py",), ("a",))))
    assert found(graph.cycle_findings(looped)) == [("graph.cycle", 1)]


def test_a_module_the_config_does_not_list_stops_the_guard() -> None:
    with pytest.raises(GuardError, match="uses the module ghost"):
        graph.cycle_findings(dataclasses.replace(CONFIG, module=(Module("a", ("a.py",), ("ghost",)),)))


@pytest.mark.parametrize(
    ("path", "line", "rule"),
    [
        ("plugins/a/red/__init__.py", "from core import low", ""),
        ("plugins/a/red/__init__.py", "from . import part", ""),
        ("plugins/a/red/__init__.py", "import blue", "graph.package"),
        ("plugins/a/red/__init__.py", "from .. import blue", "graph.climb"),
        ("plugins/a/red/part.py", "from ..blue import x", "graph.climb"),
        ("plugins/a/red/part.py", "import numpy", "graph.third-party"),
        ("core/low.py", "import red", "graph.package"),
        ("core/low.py", "import pytest", "graph.third-party"),
        ("tools/helper/gate.py", "import pytest", ""),
        ("tools/helper/gate.py", "import core", "graph.package"),
    ],
)
def test_a_package_knows_only_what_it_may(path: str, line: str, rule: str) -> None:
    others = [
        python("", "core/__init__.py"),
        python("", "plugins/a/red/other.py"),
        python("", "plugins/b/blue/other.py"),
    ]
    got = graph.package_findings(Tree(source=[python(line + "\n", path), *others]), CONFIG.graph)
    assert found(got) == ([(rule, 1)] if rule else [])


@pytest.mark.parametrize(
    ("text", "bad"),
    [
        ('[project]\nname = "core"\ndependencies = []\n', False),
        ('[project]\nname = "core"\ndependencies = ["numpy"]\n', True),
        ('[project]\nname = "red"\ndependencies = ["core"]\n', False),
        ('[project]\nname = "red"\ndependencies = ["core", "blue"]\n', True),
        ('[project]\nname = "red"\n', True),
    ],
)
def test_a_manifest_adds_no_runtime_dependency(text: str, bad: bool) -> None:
    got = graph.manifest_findings([page(text, "pyproject.toml")], CONFIG.graph)
    assert found(got) == ([("graph.dependency", 1)] if bad else [])


@pytest.mark.parametrize(
    "line", ["Toy Racer", "toy-racer", "toy_racer", "https://example.test/ToyRacer/x", "mytoyracer2", "Blobbyish"]
)
def test_the_name_of_a_game_is_found_in_every_spelling(line: str) -> None:
    got = boundary.check(Tree(text=[page(f"first\n{line}\n", "bin/run")]), CONFIG)
    assert found(got) == [("boundary.game-name", 2)]


def test_a_path_that_names_a_game_and_a_docs_page_and_a_test_are_read() -> None:
    tree = Tree(docs=[page("", "docs/ToyRacer.md")], tests=[python("a = 1  # blobby\n", "tests/test_a.py")])
    assert found(boundary.check(tree, CONFIG)) == [("boundary.game-name", 1), ("boundary.game-name", 1)]


@pytest.mark.parametrize("line", ["toys race", "a racer of toy", "blob or by", ""])
def test_a_line_that_names_no_game_passes(line: str) -> None:
    assert boundary.check(Tree(docs=[page(line)]), CONFIG) == []


@pytest.mark.parametrize(
    "line",
    [
        "zap_gun = 1",
        "class ZapGun: ...",
        "a.zapGun()",
        'a = "r_zap_gun"',
        "def f(goo): ...",
        "import goo.x",
        "f(GOO=1)",
    ],
)
def test_a_feature_of_one_game_is_found_in_code(line: str) -> None:
    assert found(boundary.check(sources(low=line + "\n"), CONFIG)) == [("boundary.game-feature", 1)]


def test_a_longer_word_a_comment_and_a_docstring_name_no_feature() -> None:
    assert boundary.check(sources(low='"""The goo."""\ngood = 1  # goo\ngoose = "google"\n'), CONFIG) == []


def test_an_entry_that_is_no_digest_stops_the_guard() -> None:
    with pytest.raises(GuardError, match="is not `length:digest`"):
        boundary.Lexicon(("blobby",))


@pytest.mark.parametrize(
    "line", ["import os\na = os.environ['A']", "import os\na = os.getenv('A')", "a = 1\nfrom os import environ"]
)
def test_a_read_of_the_environment_is_for_the_allowed_files_alone(line: str) -> None:
    assert found(effects.check(sources(low=line + "\n"), CONFIG)) == [("effect.env-forbidden", 2)]
    assert effects.check(sources(settings=line + "\n"), CONFIG) == []


@pytest.mark.parametrize(
    "call",
    [
        'open(p, "w")', 'open(p, mode="ab")', "open(p, m)", 'p.open("x")', "p.write_text(t)", "p.write_bytes(t)",
        "p.mkdir()", "p.touch()", "p.rename(q)", "p.replace(q)", "os.replace(p, q)", "os.makedirs(p)",
        "os.open(p, os.O_WRONLY | os.O_CREAT)", "shutil.copyfile(p, q)", "shutil.move(p, q)", "sqlite3.connect(p)",
        'open(p, "r+b")', "os.symlink(p, q)",
    ],
)  # fmt: skip
def test_a_write_needs_a_reason(call: str) -> None:
    bare = f"def f(p, q, t, m):\n    {call}\n"
    assert found(effects.write_findings(python(bare))) == [("effect.persistent-write", 2)]
    noted = f"def f(p, q, t, m):\n    {call}  # @PersistentWrite: the next run reads it\n"
    assert effects.write_findings(python(noted)) == []


@pytest.mark.parametrize(
    "call",
    [
        "open(p)", 'open(p, "rb")', "p.open()", 'p.open("r")', 'q.replace("a", "b")', "p.read_text()",
        "os.open(p, os.O_RDONLY)", "day.replace(year=1)", "Elf.open(p)",
    ],
)  # fmt: skip
def test_a_read_needs_no_reason(call: str) -> None:
    assert effects.write_findings(python(f"def f(p, q):\n    {call}\n")) == []


@pytest.mark.parametrize(
    "text",
    [
        "def f(p):\n    # @PersistentWrite: why\n    p.mkdir()\n",
        "# @PersistentWrite: why\n@cache\ndef f(p):\n    p.mkdir()\n    p.touch()\n",
        'def f(p):\n    """Do it.\n\n    @PersistentWrite: why\n    """\n    p.mkdir()\n',
        "# @PersistentWrite: why\n# in two lines\np.mkdir()\n",
    ],
)
def test_a_note_speaks_from_each_of_its_places(text: str) -> None:
    assert effects.write_findings(python(text)) == []


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("# @PersistentWrite:\np.mkdir()\n", 1),
        ("# @PersistentWrite\np.mkdir()\n", 1),
        ("# @PersistentWrite: why\na = 1\n", 1),
        ("a = 1\n\n# @PersistentWrite: why\n\np = 1\n", 3),
    ],
)
def test_a_note_with_no_reason_or_no_write_fails(text: str, line: int) -> None:
    assert ("effect.write-note", line) in found(effects.write_findings(python(text)))


def test_a_file_below_the_temporary_directory_needs_no_reason() -> None:
    text = """
        def f(root):
            with tempfile.TemporaryDirectory() as folder:
                script = Path(folder) / "a"
                script.write_text("x")
                os.replace(root, script)
                (Path(folder) / "b").mkdir()
    """
    assert effects.write_findings(python(text)) == []
    kept = text.replace("TemporaryDirectory()", "TemporaryDirectory(dir=root)")
    assert len(effects.write_findings(python(kept))) == 3


def test_a_marker_of_unfinished_work_fails_in_every_file() -> None:
    tree = Tree(source=[python("a = 1  # LATER\n")], text=[page("LATER: x\nlater LATERAL\n", "bin/run")])
    assert found(words.check(tree, CONFIG)) == [("text.marker", 1), ("text.marker", 1)]


@pytest.mark.parametrize(
    ("line", "bad"),
    [
        ('raise ValueError("Whoops, no file")', True),
        ('raise ValueError(f"whoops {a}")', True),
        ('Finding("x", "whoops")', True),
        ('guard.Finding("x", "whoops")', True),
        ('raise ValueError("whoopsie")', False),
        ('print("whoops")', False),
        ("raise whoops", False),
    ],
)
def test_an_error_message_holds_no_filler_word(line: str, bad: bool) -> None:
    assert found(words.check(sources(low=line + "\n"), CONFIG)) == ([("text.error-word", 1)] if bad else [])


@pytest.mark.parametrize(
    ("line", "rule"),
    [
        ("@pytest.mark.skip\ndef test_a(): ...", "test.escape"),
        ("@pytest.mark.skipif(a, reason='b')\ndef test_a(): ...", "test.escape"),
        ("@pytest.mark.xfail\ndef test_a(): ...", "test.escape"),
        ("pytest.skip('a')", "test.escape"),
        ("pytest.importorskip('a')", "test.escape"),
        ("from pytest import skip", "test.escape"),
        ("raise unittest.SkipTest", "test.escape"),
        ("time.sleep(1)", "test.sleep"),
        ("from time import sleep", "test.sleep"),
        ("await_it = asyncio.sleep(1)", "test.sleep"),
        ("import socket", "test.socket"),
        ("from socket import create_connection", "test.socket"),
        ("from http import client", "test.socket"),
        ("a = os.environ['A']", "test.env-read"),
        ("from os import getenv", "test.env-read"),
    ],
)
def test_a_test_never_escapes_sleeps_or_leaves_the_process(line: str, rule: str) -> None:
    assert found(testrules.check(one_test(line + "\n"), CONFIG)) == [(rule, 1)]


def test_a_plain_test_passes() -> None:
    text = """
        import http
        import os
        import time

        import pytest


        @pytest.mark.parametrize("a", [1])
        def test_a(a, monkeypatch):
            monkeypatch.setenv("A", "1")
            assert time.monotonic() > a.skip
            assert os.sep
            assert http.HTTPStatus.OK
    """
    assert testrules.check(one_test(text), CONFIG) == []
