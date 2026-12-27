"""Hygiene reads a checkout owned by another user: git must be told the folder is safe."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fake_git import answer, git, repositories  # noqa: F401

from cakeunbake.guard import hygiene


def test_git_passes_safe_directory(tmp_path: Path, monkeypatch) -> None:
    seen: list[list[str]] = []

    def fake_run(command, **kwargs):
        seen.append(command)
        return subprocess.CompletedProcess(command, 0, stdout=b"ok", stderr=b"")

    monkeypatch.setattr(hygiene.subprocess, "run", fake_run)
    assert hygiene.git(tmp_path, "rev-parse", "--git-dir") == "ok"
    assert seen[0][:3] == ["git", "-c", f"safe.directory={tmp_path.resolve()}"]


@pytest.mark.usefixtures("repositories")
def test_untrusted_owner_never_scans_venv(tmp_path: Path, monkeypatch) -> None:
    """A git that refuses unless safe.directory is set must still list tracked files, never rglob the venv."""
    (tmp_path / "a.txt").write_text("a\n")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "junk.txt").write_text("x\n")
    safe = f"safe.directory={tmp_path.resolve()}"

    def strict_run(command, **kwargs):
        if safe not in command:
            return subprocess.CompletedProcess(command, 128, stdout=b"", stderr=b"dubious ownership")
        return answer(command, **kwargs)

    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "a.txt")
    monkeypatch.setattr(hygiene.subprocess, "run", strict_run)
    assert hygiene.tracked_files(tmp_path) == [tmp_path / "a.txt"]
