"""The `@authenticity` tag: the three original ROM kinds, the refusals and the rendered handbook."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import Tree
from test_spec import generate, repo

from cakeunbake.cli import main
from cakeunbake.guard.lint import budget_table, lint
from cakeunbake.guard.spec import SpecError, build_pages, standalone_sources
from cakeunbake.project import ProjectError, load
from cakeunbake_n64 import plugin as n64

KINDS = "original_bug, original_quirk, original_timing"

MARKED_H = """/**
 * The clock of one actor.
 * @behavior Counts the frames of one actor.
 * @authenticity original_timing: the ROM counts frames and not seconds.
 */
typedef struct Clock {
    int frames;
} Clock;
"""

MARKED_C = """#include "game/clock.h"

/**
 * Ticks the clock.
 * @behavior Adds one frame.
 * @authenticity original_bug: the ROM adds the frame twice
 *   when the game is paused.
 * @authenticity original_quirk: the ROM never resets the count.
 * @bug The count wraps in retail.
 */
void ClockTick(Clock *clock) {
}
"""


def findings(tree: Tree, rel: str, tag: str, code: str = "void Tick(void) {\n}\n") -> list[tuple[str, int, str]]:
    """The authenticity findings of one unit whose docblock holds `tag` on its third line."""
    path = tree.root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"/**\n * Ticks.\n * {tag}\n */\n{code}")
    found = lint(load(tree.root), n64).findings
    return [(f.path, f.line, f.message) for f in found if f.rule == "style.authenticity"]


@pytest.mark.parametrize("kind", KINDS.split(", "))
def test_an_original_rom_authenticity_tag_is_clean(n64_tree: Tree, kind: str) -> None:
    assert findings(n64_tree, "src/game/doc.c", f"@authenticity {kind}: the ROM does this.") == []


@pytest.mark.parametrize("kind", ["port_bug", "hardware_artifact", "made_up", ""])
def test_another_authenticity_kind_is_refused(n64_tree: Tree, kind: str) -> None:
    ((_, line, message),) = findings(n64_tree, "src/game/doc.c", f"@authenticity {kind}: the port does this.")
    assert line == 3
    assert message.startswith("@authenticity has ")
    assert message.endswith(f"a decomp takes only {KINDS}")


@pytest.mark.parametrize("tail", [":", ":   ", ""])
def test_an_empty_authenticity_reason_is_refused(n64_tree: Tree, tail: str) -> None:
    ((_, _, message),) = findings(n64_tree, "src/game/doc.c", f"@authenticity original_bug{tail}")
    assert "original_bug has an empty reason" in message


def test_a_refused_authenticity_tag_on_a_header_struct_is_found(n64_tree: Tree) -> None:
    code = "struct Clock {\n    int frames;\n};\n"
    found = findings(n64_tree, "include/game/clock.h", "@authenticity port_bug: the port.", code)
    assert [(path, line) for path, line, _ in found] == [("include/game/clock.h", 3)]


def test_no_budget_waives_a_refused_authenticity_tag() -> None:
    with pytest.raises(ProjectError, match="cannot be above zero"):
        budget_table({"style.authenticity": 1})


def test_authenticity_lines_print_right_under_the_marked_symbol(tmp_path: Path) -> None:
    root = repo(tmp_path / "r", {"include/game/clock.h": MARKED_H, "src/game/clock.c": MARKED_C})
    out = generate(root)
    page = (out / "src/game/clock.md").read_text()
    stamp = "Authenticity: `original_timing`: the ROM counts frames and not seconds."
    assert f"struct Clock\n```\n\n{stamp}\n\n" in page
    assert (
        "void ClockTick(Clock *clock);\n```\n\n"
        "Authenticity: `original_bug`: the ROM adds the frame twice when the game is paused.\n\n"
        "Authenticity: `original_quirk`: the ROM never resets the count.\n\n"
        "Original bug: The count wraps in retail.\n\n"
    ) in page
    assert stamp in (out / "Header/Header.md").read_text()


@pytest.mark.parametrize("tag", ["port_bug: x", "hardware_artifact: x", "made_up: x", "original_bug:"])
def test_a_refused_authenticity_tag_fails_the_spec(tmp_path: Path, tag: str) -> None:
    text = f"/**\n * Starts.\n * @behavior Starts.\n * @authenticity {tag}\n */\nint main(void) {{\n}}\n"
    root = repo(tmp_path / "r", {"src/main.c": text})
    with pytest.raises(SpecError, match=r"src/main\.c:4: @authenticity"):
        build_pages(root, standalone_sources(root))
    assert main(["--project", str(root), "spec", "--out", str(tmp_path / "o")]) == 1
