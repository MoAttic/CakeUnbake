"""The centered block of a decomp README: the support art, then the restoration link or image when configured."""

from __future__ import annotations

from pathlib import Path

from cakeunbake.project import Project

SUPPORT_URL = "https://itsmo.me/support"
LIGHT, DARK = "support-colophon-light.svg", "support-colophon-dark.svg"


# @PersistentWrite: the art files are tracked files of the tree
def write_art(folder: Path) -> None:
    """Write the two support art files the block shows into the docs folder of a tree."""
    for name in (LIGHT, DARK):
        (folder / name).write_bytes((Path(__file__).parent / name).read_bytes())


def support_lines(art_rel: str) -> list[str]:
    """The support art, light or dark with the reader's color scheme, linking to the support page."""
    light, dark = f"{art_rel}/{LIGHT}", f"{art_rel}/{DARK}"
    return [
        f'  <a href="{SUPPORT_URL}">',
        "    <picture>",
        f'      <source media="(prefers-color-scheme: dark)" srcset="{dark}">',
        f'      <source media="(prefers-color-scheme: light)" srcset="{light}">',
        f'      <img src="{light}" width="340" alt="support this project">',
        "    </picture>",
        "  </a>",
    ]


def center_block(project: Project) -> str:
    """The one centered block under the notice."""
    link, image, alt = project.restoration_link, project.restoration_image, project.restoration_alt
    if image and link:
        card = [f'  <a href="{link}">', f'    <img src="{image}" width="540" alt="{alt}">', "  </a>"]
    elif image:
        card = [f'  <img src="{image}" width="540" alt="{alt}">']
    elif link:
        card = [f'  <a href="{link}">{alt or link}</a>']
    else:
        card = []
    inner = [*support_lines(project.docs_dir), *(["  <br>", *card] if card else [])]
    return "\n".join(['<p align="center">', *inner, "</p>", "", ""])
