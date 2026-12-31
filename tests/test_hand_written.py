"""`[guard] hand_written`: proven hand-written routines keep their inline assembly and stay exact."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from cakeunbake.guard.cheats import TaintCache, c_hits, clean_taints
from cakeunbake.guard.handwritten import hand_written
from cakeunbake.guard.hardware import without_hand_written
from cakeunbake.project import Project, ProjectError, load

EVIDENCE = "/* Hand-written assembly: a fixed register ABI. */"
SOURCE = "src/vu.c"


def body(name: str, comment: str) -> str:
    return f'void {name}(void) {{\n    {comment}\n    __asm__ volatile("nop");\n}}\n'


def project(root: Path, entries: list[str], text: str) -> Project:
    (root / "src").mkdir()
    (root / SOURCE).write_text(text, encoding="utf-8")
    (root / "cakeunbake.toml").write_text(
        '[project]\nname = "p"\nconsole = "n64"\nlanguages = ["c"]\n\n[[version]]\nname = "us"\n'
        'dump = "us.z64"\nhash = "0"\n',
        encoding="utf-8",
    )
    return replace(load(root), guard={"hand_written": entries})


def test_only_the_listed_routine_keeps_its_assembly(tmp_path: Path) -> None:
    text = body("listed", EVIDENCE) + body("other", EVIDENCE)
    listed = hand_written(project(tmp_path, [f"{SOURCE}:listed"], text))
    cache = TaintCache(hand_written=listed)
    assert list(clean_taints(tmp_path, SOURCE, [], cache)) == ["other"]
    left = without_hand_written(text, c_hits(text), listed, SOURCE)
    assert [hit.line for hit in left] == [7]


@pytest.mark.parametrize(
    ("entry", "comment", "message"),
    [
        (f"{SOURCE}:listed", "/* a note */", "holds no 'Hand-written assembly:' comment"),
        (f"{SOURCE}:listed", "/* Hand-written assembly: */", "holds no 'Hand-written assembly:' comment"),
        (f"{SOURCE}:gone", EVIDENCE, "defines no function gone"),
        ("src/gone.c:listed", EVIDENCE, "src/gone.c is no file"),
        ("listed", EVIDENCE, "must be a list of path:function entries"),
    ],
)
def test_an_unproven_or_stale_entry_stops_the_guard(tmp_path: Path, entry: str, comment: str, message: str) -> None:
    with pytest.raises(ProjectError, match=message):
        hand_written(project(tmp_path, [entry], body("listed", comment)))
