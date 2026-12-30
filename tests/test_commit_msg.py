"""`cakeunbake commit-msg`: one conventional subject by one human, and no attribution."""

from __future__ import annotations

from pathlib import Path

import pytest

from cakeunbake.cli import main
from cakeunbake.guard import hygiene

HUMAN = "mo <mo@example.org> 0 +0000\n"
GOOD = "feat(decomp): match prop routine\n"


def run(tmp_path: Path, message: str, monkeypatch: pytest.MonkeyPatch, ident: str | None = HUMAN) -> int:
    monkeypatch.setattr(hygiene, "git", lambda root, *args: ident)
    path = tmp_path / "message"
    path.write_text(message, encoding="utf-8")
    return main(["--project", str(tmp_path), "commit-msg", str(path)])


@pytest.mark.parametrize(
    "message",
    [
        GOOD,
        "feat(decomp): " + "a" * 86 + "\n",
        GOOD + "# Please enter the commit message\n" + hygiene.SCISSORS + "\nCo-Authored-By: x <x@example.org>\n",
    ],
)
def test_a_good_message_is_taken(tmp_path: Path, message: str, monkeypatch: pytest.MonkeyPatch) -> None:
    assert run(tmp_path, message, monkeypatch) == 0


@pytest.mark.parametrize(
    ("message", "rule"),
    [
        ("", "commit-format"),
        ("# a comment\n", "commit-format"),
        ("feat: match prop routine\n", "commit-format"),
        ("Match prop routine\n", "commit-format"),
        ("feat(decomp): match prop. Also update docs\n", "commit-format"),
        ("feat(decomp): " + "a" * 87 + "\n", "commit-format"),
        (GOOD + "\nA body.\n", "commit-format"),
        (GOOD + "\nCo-Authored-By: Alice <alice@example.org>\n", "ai-trailer"),
        ("feat(decomp): text generated with a tool\n", "ai-trailer"),
    ],
)
def test_a_bad_message_is_refused_by_rule(
    tmp_path: Path, message: str, rule: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(tmp_path, message, monkeypatch) == 1
    assert f"hygiene.{rule}" in capsys.readouterr().err


@pytest.mark.parametrize("ident", [None, "a, b <a@example.org> 0 +0000\n", "Cla" + "ude <x@example.org> 0 +0000\n"])
def test_a_commit_without_one_human_is_refused(
    tmp_path: Path, ident: str | None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(tmp_path, GOOD, monkeypatch, ident) == 1
    assert "hygiene.author" in capsys.readouterr().err
