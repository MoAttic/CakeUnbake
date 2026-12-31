"""The centered block of a decomp README: the restoration link or image, when one is configured."""

from __future__ import annotations

from cakeunbake.project import Project


def center_block(project: Project) -> str:
    """The one centered block under the notice, empty when no restoration is configured."""
    link, image, alt = project.restoration_link, project.restoration_image, project.restoration_alt
    if image and link:
        card = [f'  <a href="{link}">', f'    <img src="{image}" width="540" alt="{alt}">', "  </a>"]
    elif image:
        card = [f'  <img src="{image}" width="540" alt="{alt}">']
    elif link:
        card = [f'  <a href="{link}">{alt or link}</a>']
    else:
        return ""
    return "\n".join(['<p align="center">', *card, "</p>", "", ""])
