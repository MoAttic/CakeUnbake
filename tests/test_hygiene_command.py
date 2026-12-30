"""`cakeunbake hygiene` reads the tracked files alone, and `cakeunbake check` reads the commits too."""

from __future__ import annotations

from pathlib import Path

import pytest
from fake_git import git, repositories  # noqa: F401

from cakeunbake.cli import main

pytestmark = pytest.mark.usefixtures("repositories")


def test_a_commit_message_does_not_fail_the_tree_and_a_disc_image_does(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "cakeunbake.toml").write_text('[project]\nconsole = "ps2"\n[[version]]\nname = "a"\ndump = "d"\n')
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", "cakeunbake.toml")
    git(tmp_path, "commit", "-q", "-m", "not a conventional subject")
    assert main(["--project", str(tmp_path), "hygiene"]) == 0
    (tmp_path / "disc.iso").write_bytes(b"x")
    git(tmp_path, "add", "disc.iso")
    assert main(["--project", str(tmp_path), "hygiene"]) == 1
    assert "disc.iso: hygiene.rom" in capsys.readouterr().out
