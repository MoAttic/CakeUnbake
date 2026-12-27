"""The hygiene entry allows a small PNG under docs/assets/ and refuses every other binary file."""

from __future__ import annotations

from pathlib import Path

import pytest
from fake_git import git, repositories  # noqa: F401

from cakeunbake.guard import hygiene

PNG = b"\x89PNG\r\n\x1a\n"

pytestmark = pytest.mark.usefixtures("repositories")


def run_hygiene(root: Path, name: str, content: bytes, monkeypatch: pytest.MonkeyPatch) -> int:
    """Run the entry in a tree that tracks one extra file."""
    git(root, "init", "-q")
    (root / "README.md").write_text("# Title\n")
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    git(root, "add", "README.md", name)
    monkeypatch.chdir(root)
    return hygiene.main()


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("docs/assets/banner.png", PNG + bytes(100)),
        ("docs/assets/full.png", PNG + bytes(65528)),
        ("notes.txt", "a word like na\u00efve\n".encode()),
        ("empty.txt", b""),
    ],
)
def test_a_small_png_under_docs_assets_and_any_text_pass(
    tmp_path: Path, name: str, content: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert run_hygiene(tmp_path, name, content, monkeypatch) == 0


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("docs/banner.png", PNG + bytes(100)),
        ("docs/assets/banner.dat", PNG + bytes(100)),
        ("docs/assets/fake.png", b"MZ" + bytes(100)),
        ("docs/assets/large.png", PNG + bytes(65536)),
        ("latin.txt", b"caf\xe9\n"),
    ],
)
def test_every_other_binary_is_refused(
    tmp_path: Path, name: str, content: bytes, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_hygiene(tmp_path, name, content, monkeypatch) == 1
    assert f"{name}: hygiene.binary: binary content is never tracked" in capsys.readouterr().out


def test_an_untracked_binary_is_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "build.dat").write_bytes(b"\0" * 8)
    assert run_hygiene(tmp_path, "a.txt", b"a\n", monkeypatch) == 0
