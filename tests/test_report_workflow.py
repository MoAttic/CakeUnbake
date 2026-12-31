"""The shared report workflow: the script that lists what a decomp uploads."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "report.yml"
PROJECT = '[report]\ndocs_dir = "art"\n\n[[version]]\nname = "us"\n\n[[version]]\nname = "eu"\n'


def script() -> str:
    """The Python of the list step, which ends where the next job starts."""
    body = WORKFLOW.read_text(encoding="utf-8").split("        run: |\n", 1)[1].split("\n  upload:\n", 1)[0]
    return textwrap.dedent(body)


def run(root: Path, reports: dict[str, int], project: str = PROJECT) -> subprocess.CompletedProcess[str]:
    (root / "cakeunbake.toml").write_text(project, encoding="utf-8")
    (root / "art").mkdir()
    for name, version in reports.items():
        (root / "art" / f"report-{name}.json").write_text(json.dumps({"version": version}), encoding="utf-8")
    env = {"GITHUB_OUTPUT": str(root / "out")}
    command = [sys.executable, "-c", script()]
    return subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, check=False)


def test_every_version_of_the_project_is_listed(tmp_path: Path) -> None:
    done = run(tmp_path, {"us": 2, "eu": 2})
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "out").read_text(encoding="utf-8") == 'docs=art\nversions=["us", "eu"]\n'


@pytest.mark.parametrize(
    ("reports", "project", "message"),
    [
        ({"us": 2}, PROJECT, "report-eu.json is not there"),
        ({"us": 2, "eu": 1}, PROJECT, "report-eu.json is no objdiff version 2 report"),
        ({}, "[report]\n", "names no version"),
    ],
)
def test_a_tree_without_its_reports_stops_the_upload(
    tmp_path: Path, reports: dict[str, int], project: str, message: str
) -> None:
    done = run(tmp_path, reports, project)
    assert done.returncode != 0
    assert message in done.stderr
    assert not (tmp_path / "out").exists()
