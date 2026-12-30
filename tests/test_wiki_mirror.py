"""`cakeunbake wiki-mirror` writes docs/ under flat page names and stops on a broken or doubled one."""

from __future__ import annotations

from pathlib import Path

import pytest

from cakeunbake.cli import main


def mirrored(tmp_path: Path, files: dict[str, str]) -> tuple[int, dict[str, str]]:
    docs, wiki = tmp_path / "docs", tmp_path / "wiki"
    for name, text in files.items():
        (docs / name).parent.mkdir(parents=True, exist_ok=True)
        (docs / name).write_text(text, encoding="utf-8")
    code = main(["wiki-mirror", str(docs), str(wiki)])
    return code, {p.name: p.read_text(encoding="utf-8") for p in wiki.glob("*.md")}


def test_nested_links_take_flat_names_and_data_files_keep_their_place(tmp_path: Path) -> None:
    files = {
        "src/a/b.md": "[up](../../Home.md) [c](c.md#x) `v[0](y)` [web](https://example.org) [map](../../Art/m.svg)\n",
        "src/a/c.md": "",
        "Home.md": "[b](src/a/b.md) [c](src--a--c)\n",
        "Art/m.svg": "<svg/>",
    }
    code, pages = mirrored(tmp_path, files)
    assert code == 0
    assert (
        pages["src--a--b.md"] == "[up](Home) [c](src--a--c#x) `v[0](y)` [web](https://example.org) [map](Art/m.svg)\n"
    )
    assert pages["Home.md"] == "[b](src--a--b) [c](src--a--c)\n"
    assert (tmp_path / "wiki" / "Art" / "m.svg").read_text() == "<svg/>"


@pytest.mark.parametrize(
    ("files", "said"),
    [({"Home.md": "[gone](Gone.md)\n"}, "broken link"), ({"Home.md": "", "Findings/Home.md": ""}, "is both")],
)
def test_a_folder_one_flat_wiki_cannot_hold_stops_the_mirror(
    tmp_path: Path, files: dict[str, str], said: str, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _ = mirrored(tmp_path, files)
    assert code == 1
    assert said in capsys.readouterr().err


def test_a_missing_docs_folder_is_refused(tmp_path: Path) -> None:
    assert main(["wiki-mirror", str(tmp_path / "none"), str(tmp_path / "wiki")]) == 1
