"""Phase 2 stays open until a decomp locates its random generator: the draws and the state a port seeds."""

from __future__ import annotations

import pytest
from conftest import RNG_TABLE, Tree
from test_guard import build_tree, run_cli, states_of

from cakeunbake.project import ProjectError

NAMED = 'draws = ["PlayerUpdate"]\nstate = ["gRandomState"]\n'


def retable(tree: Tree, table: str) -> None:
    """Write `table` in place of the `[rng]` table of the fixture."""
    path = tree.root / "cakeunbake.toml"
    path.write_text(path.read_text().replace(RNG_TABLE, table))


def test_a_located_generator_closes_phase_two(n64_tree: Tree) -> None:
    build_tree(n64_tree)
    got = states_of(n64_tree)
    assert got[2].done
    assert "0 unlocated random generator names" in got[2].detail


@pytest.mark.parametrize(
    ("table", "count"),
    [
        ("", 1),
        ('[rng]\ndraws = ["Gone"]\nstate = ["gRandomState"]\n', 1),
        ('[rng]\ndraws = ["gRandomState"]\nstate = ["PlayerUpdate"]\n', 2),
    ],
)
def test_an_unlocated_generator_holds_the_native_port_shut(n64_tree: Tree, table: str, count: int) -> None:
    build_tree(n64_tree)
    retable(n64_tree, table)
    got = states_of(n64_tree)
    assert not got[2].done
    assert f"{count} unlocated random generator names" in got[2].detail
    assert run_cli(n64_tree, "phase", "--unlock", "recomp") == 0
    assert run_cli(n64_tree, "phase", "--unlock", "native") == 1


@pytest.mark.parametrize(
    "keys",
    [
        'draws = ["PlayerUpdate"]\n',
        f"{NAMED}seed = 1\n",
        'draws = []\nstate = ["gRandomState"]\n',
        'draws = "PlayerUpdate"\nstate = ["gRandomState"]\n',
    ],
)
def test_a_wrong_generator_table_is_refused(n64_tree: Tree, keys: str) -> None:
    build_tree(n64_tree)
    retable(n64_tree, f"[rng]\n{keys}")
    with pytest.raises(ProjectError, match=r"\[rng\] takes exactly"):
        states_of(n64_tree)
