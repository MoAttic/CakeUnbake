"""The shared report workflow: the script that lists what a decomp uploads."""

from __future__ import annotations

import json
import runpy
import textwrap
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "report.yml"
PROJECT = '[report]\ndocs_dir = "art"\n\n[[version]]\nname = "us"\n\n[[version]]\nname = "eu"\n'


def script() -> str:
    """The Python of the list step, which ends where the next job starts."""
    body = WORKFLOW.read_text(encoding="utf-8").split("        run: |\n", 1)[1].split("\n  upload:\n", 1)[0]
    return textwrap.dedent(body)


def run(root: Path, monkeypatch: pytest.MonkeyPatch, reports: dict[str, int], project: str = PROJECT) -> None:
    (root / "cakeunbake.toml").write_text(project, encoding="utf-8")
    (root / "art").mkdir()
    for name, version in reports.items():
        (root / "art" / f"report-{name}.json").write_text(json.dumps({"version": version}), encoding="utf-8")
    (root / "list_reports.py").write_text(script(), encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.setenv("GITHUB_OUTPUT", str(root / "out"))
    runpy.run_path(str(root / "list_reports.py"))


def test_every_version_of_the_project_is_listed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run(tmp_path, monkeypatch, {"us": 2, "eu": 2})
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
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reports: dict[str, int], project: str, message: str
) -> None:
    with pytest.raises(SystemExit, match=message):
        run(tmp_path, monkeypatch, reports, project)
    assert not (tmp_path / "out").exists()
